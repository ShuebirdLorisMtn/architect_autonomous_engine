"""Explicit integration registry. Providers are inactive until configured and verified."""
import os
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

@dataclass
class IntegrationStatus:
    name: str
    category: str
    status: str
    description: str

class TrendsRSS:
    name = "Google Trends RSS"
    def fetch(self, geo="US"):
        url = "https://trends.google.com/trending/rss?geo=" + geo
        request = urllib.request.Request(url, headers={"User-Agent":"TheArchitect/2.0"})
        with urllib.request.urlopen(request, timeout=20) as response:
            root = ET.fromstring(response.read())
        ns = {"ht":"https://trends.google.com/trending/rss"}
        rows=[]
        for item in root.findall(".//item"):
            title=item.findtext("title") or ""
            traffic=item.findtext("ht:approx_traffic",default="",namespaces=ns)
            if title: rows.append({"topic":title,"approx_traffic":traffic or None,"source":url})
        return rows

class IntegrationRegistry:
    def statuses(self):
        return [
            IntegrationStatus("OpenAI-compatible model","AI model","configured" if os.getenv("ARCHITECT_MODEL_BASE_URL") else "not_configured","Optional hosted or local Ollama-compatible endpoint."),
            IntegrationStatus("Google Trends RSS","Market signals","available","Public RSS feed; network access is required and data must be cited with retrieval time."),
            IntegrationStatus("Supplier verification","Sourcing","not_configured","Requires a selected provider, verified API contract and credentials."),
            IntegrationStatus("Commerce / checkout","Commerce","not_configured","Requires merchant account, payment configuration, tax and fulfillment review."),
            IntegrationStatus("Social publishing","Distribution","not_configured","Requires platform OAuth, permissions and per-channel owner approval."),
            IntegrationStatus("Cloud deployment","Hosting","not_configured","Requires a hosting adapter, scoped credentials, staging and rollback."),
            IntegrationStatus("Email / CRM","Customer operations","not_configured","Requires consent-aware provider integration and owner approval.")
        ]

    def market_signals(self, geo="US"):
        try:
            data=TrendsRSS().fetch(geo)
            return {"status":"success","retrieved_count":len(data),"items":data,"warning":"Trend signals are not proof of purchase intent."}
        except Exception as exc:
            return {"status":"unavailable","retrieved_count":0,"items":[],"warning":str(exc)}
