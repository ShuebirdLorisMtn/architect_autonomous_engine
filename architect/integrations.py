"""Explicit external research adapters with provenance and conservative signal semantics."""
import csv
import hashlib
import io
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import chain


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


class CensusCBPStateData:
    """2023 Census County Business Patterns state data for employer-market structure."""

    name = "U.S. Census Bureau County Business Patterns"
    dataset_year = 2023
    naics_vintage = "2017"
    source_url = "https://www2.census.gov/programs-surveys/cbp/datasets/2023/cbp23st.zip"
    _zip_cache = None
    _cache_lock = threading.Lock()
    _states = {
        "01": "Alabama", "02": "Alaska", "04": "Arizona", "05": "Arkansas",
        "06": "California", "08": "Colorado", "09": "Connecticut", "10": "Delaware",
        "11": "District of Columbia", "12": "Florida", "13": "Georgia", "15": "Hawaii",
        "16": "Idaho", "17": "Illinois", "18": "Indiana", "19": "Iowa",
        "20": "Kansas", "21": "Kentucky", "22": "Louisiana", "23": "Maine",
        "24": "Maryland", "25": "Massachusetts", "26": "Michigan", "27": "Minnesota",
        "28": "Mississippi", "29": "Missouri", "30": "Montana", "31": "Nebraska",
        "32": "Nevada", "33": "New Hampshire", "34": "New Jersey", "35": "New Mexico",
        "36": "New York", "37": "North Carolina", "38": "North Dakota", "39": "Ohio",
        "40": "Oklahoma", "41": "Oregon", "42": "Pennsylvania", "44": "Rhode Island",
        "45": "South Carolina", "46": "South Dakota", "47": "Tennessee", "48": "Texas",
        "49": "Utah", "50": "Vermont", "51": "Virginia", "53": "Washington",
        "54": "West Virginia", "55": "Wisconsin", "56": "Wyoming",
        "60": "American Samoa", "66": "Guam", "69": "Northern Mariana Islands",
        "72": "Puerto Rico", "78": "U.S. Virgin Islands",
    }

    def __init__(self, downloader=None):
        self.downloader = downloader
        self.failures = []
        self.last_response = None

    def _download(self):
        request = urllib.request.Request(
            self.source_url,
            headers={"User-Agent": "TheArchitect-Research/1.0"},
        )
        with urllib.request.urlopen(request, timeout=25) as response:
            raw = response.read(15_000_001)
        if len(raw) > 15_000_000:
            raise ValueError("Census CBP state dataset exceeded the permitted download size")
        return raw

    def _zip_bytes(self):
        if self.downloader is not None:
            raw = self.downloader(self.source_url)
            if len(raw) > 15_000_000:
                raise ValueError("Census CBP state dataset exceeded the permitted download size")
            return raw, hashlib.sha256(raw).hexdigest(), datetime.now(timezone.utc).isoformat()
        with self._cache_lock:
            if self.__class__._zip_cache is None:
                raw = self._download()
                self.__class__._zip_cache = (
                    raw,
                    hashlib.sha256(raw).hexdigest(),
                    datetime.now(timezone.utc).isoformat(),
                )
            return self.__class__._zip_cache

    @staticmethod
    def _integer(value, noise_flag=None):
        if noise_flag == "N":
            return None
        value = str(value or "").strip()
        if not value or not value.lstrip("-").isdigit():
            return None
        return int(value)

    def search_by_naics(self, naics_codes, limit=20):
        self.failures = []
        self.last_response = None
        codes = sorted({
            str(code).strip() for code in (naics_codes or [])
            if str(code).strip().isdigit() and len(str(code).strip()) == 6
        })
        if not codes:
            return []
        try:
            raw, checksum, fetched_at = self._zip_bytes()
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                candidates = [
                    info for info in archive.infolist()
                    if info.filename.lower().endswith((".txt", ".csv"))
                ]
                if not candidates:
                    raise ValueError("Census CBP ZIP did not contain a text or CSV data file")
                data_file = next(
                    (
                        item for item in candidates
                        if item.filename.lower().replace("\\", "/").split("/")[-1] == "cbp23st.txt"
                    ),
                    candidates[0],
                )
                if data_file.file_size > 100_000_000:
                    raise ValueError("Census CBP state data file exceeded the permitted size")
                content = archive.read(data_file).decode("utf-8-sig")
            reader = csv.reader(io.StringIO(content))
            first = next(reader, None)
            if not first:
                raise ValueError("Census CBP state data file was empty")
            normalized_first = [item.strip().upper() for item in first]
            if "FIPSTATE" in normalized_first and "NAICS" in normalized_first:
                header = {name: index for index, name in enumerate(normalized_first)}
                rows_iter = reader
            else:
                header = {
                    "FIPSTATE": 0, "NAICS": 1, "LFO": 2, "EMP_NF": 3,
                    "EMP": 4, "QP1_NF": 5, "QP1": 6, "AP_NF": 7,
                    "AP": 8, "EST": 9,
                }
                rows_iter = chain([first], reader)

            results = []
            for row in rows_iter:
                try:
                    state_code = row[header["FIPSTATE"]].strip().zfill(2)
                    naics = row[header["NAICS"]].strip()
                    lfo = row[header["LFO"]].strip()
                    if naics not in codes or lfo != "-" or state_code not in self._states:
                        continue
                    emp_flag = row[header["EMP_NF"]].strip()
                    qp1_flag = row[header["QP1_NF"]].strip()
                    ap_flag = row[header["AP_NF"]].strip()
                    results.append({
                        "state_fips": state_code,
                        "state": self._states[state_code],
                        "naics": naics,
                        "naics_vintage": self.naics_vintage,
                        "legal_form_scope": "all establishments",
                        "establishments": self._integer(row[header["EST"]]),
                        "employees": self._integer(row[header["EMP"]], emp_flag),
                        "first_quarter_payroll_thousands": self._integer(row[header["QP1"]], qp1_flag),
                        "annual_payroll_thousands": self._integer(row[header["AP"]], ap_flag),
                        "noise_flags": {
                            "employees": emp_flag,
                            "first_quarter_payroll": qp1_flag,
                            "annual_payroll": ap_flag,
                        },
                    })
                except (IndexError, KeyError, ValueError):
                    continue
            results.sort(
                key=lambda item: item["establishments"] if item["establishments"] is not None else -1,
                reverse=True,
            )
            results = results[:max(1, min(int(limit), 500))]
            self.last_response = {
                "source_url": self.source_url,
                "dataset_year": self.dataset_year,
                "naics_vintage": self.naics_vintage,
                "content_sha256": checksum,
                "fetched_at": fetched_at,
                "data_file": data_file.filename,
                "matched_naics_codes": codes,
                "result_count": len(results),
                "results": results,
                "scope_limitations": [
                    "Covers employer establishments with paid employees; nonemployer businesses are excluded.",
                    "Employment and payroll values include Census noise flags and must be interpreted with those flags.",
                    "The dataset uses 2017 NAICS codes and is reference year 2023.",
                    "Establishment counts measure existing employer establishments, not unmet demand, capacity, profitability, or market share.",
                ],
            }
            return results
        except Exception as exc:
            self.failures.append({
                "source": self.name,
                "query": codes,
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
            IntegrationStatus("Census County Business Patterns 2023", "Market structure", "available",
                "State-level employer establishments, employment and payroll by 2017 NAICS; nonemployers excluded, payroll/employment carry noise flags, and award-code joins remain provisional pending concordance review."),
            IntegrationStatus("Public source reachability", "Evidence", "available",
                "Safe HTTPS page checks and public API response capture; reachability does not prove claims."),
            *self._provider_statuses()
        ]

    @staticmethod
    def _provider_statuses():
        from .providers import (
            SupplierProvider, CommerceProvider, SocialProvider, DeploymentProvider,
            CRMProvider, GitHubRepositoryProvider, DNSProvider, HostingProvider, StripeProvider, SearchIntentProvider,
        )
        adapters = [
            ("Supplier RFQ / quotes","Sourcing",SupplierProvider(),
             "Configured supplier API client; outbound RFQs still require ActionGateway approval or eligible Trusted policy."),
            ("Commerce / checkout","Commerce",CommerceProvider(),
             "Configured commerce API client; signed provider webhooks are required for paid ledger events."),
            ("Social campaigns","Distribution",SocialProvider(),
             "Configured social API client; paid campaigns are budgeted and gateway-controlled."),
            ("Cloud deployment","Hosting",DeploymentProvider(),
             "Configured deployment API client; staging checks and emergency-stop rollback controls apply."),
            ("Email / CRM","Customer operations",CRMProvider(),
             "Configured CRM API client with consent, suppression and rate-limit enforcement."),
            ("Git repository","Development",GitHubRepositoryProvider(),
             "Configured GitHub API client for repository creation and content pushes."),
            ("DNS provisioning","Infrastructure",DNSProvider(),
             "Configured DNS API client; destructive record changes require owner approval."),
            ("Static / container hosting","Infrastructure",HostingProvider(),
             "Configured hosting API client; production changes remain owner-gated."),
            ("Stripe setup","Payments",StripeProvider(),
             "Configured Stripe API client; payment account and webhook setup remain owner-gated."),
            ("Search intent / CPC","Market signals",SearchIntentProvider(),
             "Configured search-volume and CPC feed; all billable queries pass through ActionGateway and do not prove demand."),
        ]
        return [
            IntegrationStatus(name,category,adapter.health()["status"],detail)
            for name,category,adapter,detail in adapters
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
