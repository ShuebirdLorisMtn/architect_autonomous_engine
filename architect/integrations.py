"""Explicit external research adapters with provenance and conservative signal semantics."""
import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass
class IntegrationStatus:
    name: str
    category: str
    status: str
    description: str


class TrendsRSS:
    name = "Google Trends RSS"

    def fetch(self, geo="US"):
        if not isinstance(geo, str) or len(geo) != 2 or not geo.isalpha():
            raise ValueError("Geography must be a two-letter country code")
        url = "https://trends.google.com/trending/rss?geo=" + geo.upper()
        request = urllib.request.Request(url, headers={"User-Agent": "TheArchitect/2.0"})
        with urllib.request.urlopen(request, timeout=8) as response:
            root = ET.fromstring(response.read())
        ns = {"ht": "https://trends.google.com/trending/rss"}
        rows = []
        for item in root.findall(".//item"):
            title = item.findtext("title") or ""
            traffic = item.findtext("ht:approx_traffic", default="", namespaces=ns)
            if title:
                rows.append({
                    "topic": title.strip(),
                    "approx_traffic": traffic or None,
                    "source": url,
                    "source_name": self.name,
                    "signal_type": "search_trend",
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                    "interpretation_limit": "Search attention is not proof of purchase intent or profitable demand.",
                })
        return rows


class GoogleNewsRSS:
    """Broad industry monitoring. Headlines are leads for verification, never demand proof."""
    name = "Google News RSS"
    QUERIES = (
        '"shortage" OR "backlog" business industry',
        '"new market" OR "growing demand" small business',
        '"supplier" OR "manufacturing capacity" shortage',
        '"business expansion" OR "new facility" industry',
        '"digital services" OR "software demand" industry',
        '"local services" demand shortage',
        '"small business acquisition" OR "business for sale"',
        '"search fund" acquisition small business',
        '"independent sponsor" acquisition business',
        '"business buyer" acquisition market',
        '"owner retirement" business succession sale',
        '"strategic acquisition" small company',
        '"construction backlog" OR "contractor shortage"',
        '"healthcare access" OR "clinic shortage" local',
        '"logistics capacity" OR "warehouse demand"',
        '"food production" OR "agriculture processing" expansion',
        '"repair services" OR "equipment maintenance" backlog',
        '"energy efficiency" OR "grid infrastructure" investment',
        '"housing shortage" OR "property management" demand',
        '"education services" OR "workforce training" demand',
        '"recycling" OR "waste management" capacity',
        '"specialty manufacturing" OR "industrial supplier" expansion',
    )

    def __init__(self):
        self.failures = []

    def fetch(self, limit_per_query=20):
        self.failures = []

        def fetch_one(index, query):
            params = urllib.parse.urlencode({"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})
            url = "https://news.google.com/rss/search?" + params
            request = urllib.request.Request(url, headers={"User-Agent": "TheArchitect/2.0"})
            try:
                with urllib.request.urlopen(request, timeout=6) as response:
                    root = ET.fromstring(response.read())
                rows = []
                for item in root.findall(".//item")[:limit_per_query]:
                    title = (item.findtext("title") or "").strip()
                    link = (item.findtext("link") or "").strip()
                    published = (item.findtext("pubDate") or "").strip()
                    source_el = item.find("source")
                    publisher = (source_el.text or "").strip() if source_el is not None else "Google News RSS"
                    if not title or not link:
                        continue
                    rows.append({
                        "topic": title,
                        "approx_traffic": None,
                        "source": link,
                        "source_name": publisher,
                        "signal_type": "industry_news",
                        "query": query,
                        "published_at": published,
                        "observed_at": datetime.now(timezone.utc).isoformat(),
                        "interpretation_limit": "A news headline is a research lead, not verified demand, market size, or an investment case.",
                    })
                return index, rows, None
            except Exception as exc:
                return index, [], {
                    "source": self.name,
                    "query": query,
                    "error": str(exc),
                }

        # Bounded parallelism prevents one slow RSS query from blocking the entire discovery cycle.
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda pair: fetch_one(pair[0], pair[1]),
                enumerate(self.QUERIES),
            ))
        rows = []
        for _, found, failure in sorted(results, key=lambda item: item[0]):
            rows.extend(found)
            if failure:
                self.failures.append(failure)
        return rows

    def fetch_topic(self, topic, limit=10):
        """Find related publisher coverage for one signal; results remain secondary-source leads."""
        query = '"' + str(topic or "").strip().replace('"', "")[:180] + '"'
        params = urllib.parse.urlencode({"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})
        url = "https://news.google.com/rss/search?" + params
        request = urllib.request.Request(url, headers={"User-Agent": "TheArchitect/2.0"})
        self.failures = []
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                root = ET.fromstring(response.read())
            rows = []
            for item in root.findall(".//item")[:max(1, min(int(limit), 20))]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                published = (item.findtext("pubDate") or "").strip()
                source_el = item.find("source")
                publisher = (source_el.text or "").strip() if source_el is not None else "Google News RSS"
                if not title or not link:
                    continue
                rows.append({
                    "topic": title,
                    "approx_traffic": None,
                    "source": link,
                    "source_name": publisher,
                    "signal_type": "related_industry_news",
                    "query": query,
                    "published_at": published,
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                    "interpretation_limit": "Related news coverage is secondary-source research, not direct buyer evidence or proof of demand.",
                })
            return rows
        except Exception as exc:
            self.failures.append({"source": self.name, "query": query, "error": str(exc)})
            return []

    def fetch_primary_topic(self, topic, limit=5):
        """Search government and academic domains; domain type is a lead, not source-truth certification."""
        phrase = '"' + str(topic or "").strip().replace('"', "")[:160] + '"'
        queries = [phrase + " site:.gov", phrase + " site:.edu"]

        def fetch_one(index, query):
            params = urllib.parse.urlencode({"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})
            url = "https://news.google.com/rss/search?" + params
            request = urllib.request.Request(url, headers={"User-Agent": "TheArchitect/2.0"})
            try:
                with urllib.request.urlopen(request, timeout=8) as response:
                    root = ET.fromstring(response.read())
                rows = []
                for item in root.findall(".//item")[:max(1, min(int(limit), 10))]:
                    title = (item.findtext("title") or "").strip()
                    link = (item.findtext("link") or "").strip()
                    published = (item.findtext("pubDate") or "").strip()
                    source_el = item.find("source")
                    publisher = (source_el.text or "").strip() if source_el is not None else "Google News RSS"
                    if title and link:
                        rows.append({
                            "topic": title,
                            "approx_traffic": None,
                            "source": link,
                            "source_name": publisher,
                            "signal_type": "public_source_candidate",
                            "query": query,
                            "published_at": published,
                            "observed_at": datetime.now(timezone.utc).isoformat(),
                            "interpretation_limit": "Government/academic domain match is a source lead; it does not by itself prove the reported claim or buyer demand.",
                        })
                return index, rows, None
            except Exception as exc:
                return index, [], {"source": self.name, "query": query, "error": str(exc)}

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(
                lambda pair: fetch_one(pair[0], pair[1]), enumerate(queries)
            ))
        rows = []
        for _, found, failure in sorted(results, key=lambda item: item[0]):
            rows.extend(found)
            if failure:
                self.failures.append(failure)
        return rows


class USASpendingAPI:
    """Free public federal contract-award search; records are procurement signals, not private demand."""

    name = "USAspending.gov API"
    endpoint = "https://api.usaspending.gov/api/v2/search/spending_by_award/"

    def __init__(self):
        self.failures = []
        self.last_response = None

    def search_awards(self, topic, limit=10, years=5):
        end_date = datetime.now(timezone.utc).date()
        start_date = end_date - timedelta(days=365 * max(1, min(int(years), 10)))
        stopwords = {
            "the", "and", "for", "from", "with", "that", "this", "into",
            "after", "before", "amid", "over", "under", "near", "across",
            "report", "reports", "reported", "says", "said",
        }
        terms = [
            word for word in re.findall(r"[A-Za-z0-9]{3,}", str(topic or "").lower())
            if word not in stopwords
        ][:6]
        search_phrase = " ".join(terms) or str(topic or "").strip()[:100]
        payload = {
            "filters": {
                "award_type_codes": ["A", "B", "C", "D"],
                "keywords": [search_phrase],
                "time_period": [{
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                }],
            },
            "fields": [
                "Award ID", "Recipient Name", "Start Date", "End Date",
                "Award Amount", "Awarding Agency", "Description", "NAICS",
                "Place of Performance State Code", "Recipient UEI",
                "generated_internal_id", "Award Type", "Base Obligation Date",
            ],
            "page": 1,
            "limit": max(1, min(int(limit), 10)),
            "sort": "Award Amount",
            "order": "desc",
            "subawards": False,
            "spending_level": "awards",
        }
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "TheArchitect-Research/1.0",
            },
            method="POST",
        )
        self.failures = []
        self.last_response = None
        try:
            with urllib.request.urlopen(request, timeout=12) as response:
                raw = response.read(1_500_001)
                if len(raw) > 1_500_000:
                    raise ValueError("USAspending response exceeded the permitted size")
                data = json.loads(raw.decode("utf-8"))
            results = data.get("results") or []
            normalized = []
            for row in results:
                normalized.append({
                    "award_id": row.get("Award ID"),
                    "recipient_name": row.get("Recipient Name"),
                    "award_amount": row.get("Award Amount"),
                    "awarding_agency": row.get("Awarding Agency"),
                    "description": row.get("Description"),
                    "naics": row.get("NAICS"),
                    "place_of_performance_state_code": row.get("Place of Performance State Code"),
                    "start_date": row.get("Start Date"),
                    "end_date": row.get("End Date"),
                    "award_type": row.get("Award Type"),
                    "generated_internal_id": row.get("generated_internal_id"),
                    "recipient_uei": row.get("Recipient UEI"),
                })
            self.last_response = {
                "request": payload,
                "result_count": len(normalized),
                "page_metadata": data.get("page_metadata"),
                "messages": data.get("messages") or [],
                "results": normalized,
                "response_sha256": hashlib.sha256(raw).hexdigest(),
                "fetched_at": datetime.now(timezone.utc).isoformat(),
            }
            return normalized
        except Exception as exc:
            self.failures.append({
                "source": self.name,
                "query": str(topic or "")[:180],
                "error": str(exc),
            })
            return []


class IntegrationRegistry:
    def statuses(self):
        return [
            IntegrationStatus("OpenAI-compatible model", "AI model",
                "configured" if os.getenv("ARCHITECT_MODEL_BASE_URL") else "not_configured",
                "Optional hosted or local Ollama-compatible endpoint."),
            IntegrationStatus("Google Trends RSS", "Market signals", "available",
                "Public search-interest feed; attention is not purchase intent."),
            IntegrationStatus("Google News RSS", "Industry monitoring", "available",
                "Public industry headlines; each item is a lead requiring primary-source verification."),
            IntegrationStatus("USAspending.gov API", "Government procurement", "available",
                "Federal contract awards are public-data signals, not open solicitations or direct buyer validation."),
            IntegrationStatus("Public source reachability", "Evidence", "available",
                "Safe HTTPS page checks and public API response capture; reachability does not prove claims."),
            IntegrationStatus("Supplier verification", "Sourcing", "not_configured",
                "Requires a selected provider, verified API contract and credentials."),
            IntegrationStatus("Commerce / checkout", "Commerce", "not_configured",
                "Requires merchant account, payment configuration, tax and fulfillment review."),
            IntegrationStatus("Social publishing", "Distribution", "not_configured",
                "Requires platform OAuth, permissions and per-channel owner approval."),
            IntegrationStatus("Cloud deployment", "Hosting", "not_configured",
                "Requires a hosting adapter, scoped credentials, staging and rollback."),
            IntegrationStatus("Email / CRM", "Customer operations", "not_configured",
                "Requires consent-aware provider integration and owner approval.")
        ]

    def market_signals(self, geo="US"):
        items, failures = [], []
        for adapter in (TrendsRSS(), GoogleNewsRSS()):
            try:
                items.extend(adapter.fetch(geo) if isinstance(adapter, TrendsRSS) else adapter.fetch())
                failures.extend(getattr(adapter, "failures", []))
            except Exception as exc:
                failures.append({"source": adapter.name, "error": str(exc)})
        status = "success" if items else "unavailable"
        return {
            "status": status,
            "retrieved_count": len(items),
            "items": items,
            "source_failures": failures,
            "warning": "These are discovery signals only. They do not establish customer demand, willingness to pay, supplier availability, profitability, or permission to invest.",
        }
