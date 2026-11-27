"""Zero-cost DNS, MX, SPF, DMARC & RDAP Intelligence connector.

Role: ENRICHMENT.
100% free, no API key, never blocked by Cloudflare/WAF or JS SPAs:
- DNS MX lookup -> proves mail-receiving readiness + identifies email suite (Google Workspace, M365, etc.)
- DNS TXT/SPF/DMARC -> detects paid enterprise SaaS & phone/UCaaS tools (HubSpot, Salesforce,
  Zendesk, Intercom, Stripe, Atlassian, Zoom, RingCentral, 8x8, Twilio, SendGrid) + security posture
- RDAP (https://rdap.org/domain/{domain}) -> official domain registration date, age, & active status
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any, Optional

import dns.resolver
import httpx

from ..cache import cache_get, cache_set, get_rate_limiter, make_cache_key
from .base import (
    BaseConnector,
    ConnectorResult,
    ConnectorRole,
    ConnectorStatus,
    DiscoveryQuery,
    EnrichmentQuery,
)
from .entity_hygiene import normalize_domain


_MX_PROVIDERS: list[tuple[str, str]] = [
    ("google.com", "Google Workspace"),
    ("googlemail.com", "Google Workspace"),
    ("outlook.com", "Microsoft 365"),
    ("protection.outlook.com", "Microsoft 365"),
    ("pphosted.com", "Proofpoint Email Security"),
    ("mimecast.com", "Mimecast Email Security"),
    ("barracudanetworks.com", "Barracuda Email Security"),
    ("protonmail.ch", "Proton Mail"),
    ("fastmail.com", "Fastmail"),
    ("zoho.com", "Zoho Mail"),
    ("amazonses.com", "Amazon SES"),
]

_TXT_TECH_SIGNATURES: list[tuple[str, str, str]] = [
    # (substring, tool_name, category)
    ("hubspot", "HubSpot", "CRM / Marketing"),
    ("salesforce.com", "Salesforce", "CRM"),
    ("_spf.salesforce.com", "Salesforce", "CRM"),
    ("pardot.com", "Salesforce Pardot", "Marketing Automation"),
    ("mktomail.com", "Marketo", "Marketing Automation"),
    ("mail.zendesk.com", "Zendesk", "Support"),
    ("intercom.io", "Intercom", "Support / Messaging"),
    ("sendgrid.net", "SendGrid", "Email Infra"),
    ("postmarkapp.com", "Postmark", "Email Infra"),
    ("mailgun.org", "Mailgun", "Email Infra"),
    ("mandrillapp.com", "Mailchimp Mandrill", "Email Infra"),
    ("amazonses.com", "Amazon SES", "Cloud / Email"),
    ("atlassian-domain-verification", "Atlassian (Jira/Confluence)", "Engineering"),
    ("slack-domain-verification", "Slack", "Collaboration"),
    ("stripe-verification", "Stripe", "Payments"),
    ("docusign", "DocuSign", "Sales Ops"),
    ("miro-verification", "Miro", "Collaboration"),
    ("notion-domain-verification", "Notion", "Collaboration"),
    ("openai-domain-verification", "OpenAI Enterprise", "AI"),
    ("anthropic-domain-verification", "Anthropic Claude", "AI"),
    ("zoom-domain-verification", "Zoom", "Phone / UCaaS"),
    ("ringcentral", "RingCentral", "Phone / UCaaS"),
    ("8x8.com", "8x8", "Phone / UCaaS"),
    ("dialpad", "Dialpad", "Phone / UCaaS"),
    ("aircall", "Aircall", "Phone / UCaaS"),
    ("twilio", "Twilio", "Phone / Communications"),
    ("cloudflare", "Cloudflare", "CDN / Security"),
    ("aws", "AWS", "Cloud"),
    ("ms=", "Microsoft 365", "Productivity"),
    ("google-site-verification", "Google Search Console", "Analytics"),
    ("apple-domain-verification", "Apple Business", "IT"),
    ("facebook-domain-verification", "Meta Ads", "Marketing"),
    ("brevo", "Brevo", "Email Marketing"),
    ("klaviyo", "Klaviyo", "Marketing Automation"),
    ("apollo", "Apollo.io", "Sales Tech"),
    ("outreach.io", "Outreach", "Sales Engagement"),
    ("salesloft", "Salesloft", "Sales Engagement"),
]


def _sync_dns_inspect(domain: str) -> dict[str, Any]:
    """Perform fast local DNS MX, TXT, and DMARC queries."""
    resolver = dns.resolver.Resolver()
    resolver.lifetime = 4.0
    resolver.timeout = 2.0

    mx_hosts: list[str] = []
    email_provider: Optional[str] = None
    txt_records: list[str] = []
    dmarc_records: list[str] = []
    detected_tools: list[str] = []
    phone_system: Optional[str] = None

    try:
        answers = resolver.resolve(domain, "MX")
        mx_hosts = sorted(str(r.exchange).rstrip(".").lower() for r in answers)
        for host in mx_hosts:
            for sig, label in _MX_PROVIDERS:
                if sig in host:
                    email_provider = label
                    break
            if email_provider:
                break
    except Exception:
        pass

    try:
        answers = resolver.resolve(domain, "TXT")
        for r in answers:
            txt = "".join(
                part.decode("utf-8", errors="ignore") if isinstance(part, bytes) else str(part)
                for part in r.strings
            )
            txt_records.append(txt)
    except Exception:
        pass

    try:
        answers = resolver.resolve(f"_dmarc.{domain}", "TXT")
        for r in answers:
            txt = "".join(
                part.decode("utf-8", errors="ignore") if isinstance(part, bytes) else str(part)
                for part in r.strings
            )
            dmarc_records.append(txt)
    except Exception:
        pass

    all_txt_lower = "\n".join(txt_records).lower()
    seen_tools: set[str] = set()
    for sig, tool_name, category in _TXT_TECH_SIGNATURES:
        if sig in all_txt_lower and tool_name not in seen_tools:
            seen_tools.add(tool_name)
            detected_tools.append(tool_name)
            if category == "Phone / UCaaS" and phone_system is None:
                phone_system = tool_name

    if email_provider and email_provider not in seen_tools:
        detected_tools.insert(0, email_provider)

    has_spf = any("v=spf1" in t.lower() for t in txt_records)
    dmarc_policy = "missing"
    for d in dmarc_records:
        dl = d.lower()
        if "p=reject" in dl:
            dmarc_policy = "reject"
        elif "p=quarantine" in dl:
            dmarc_policy = "quarantine"
        elif "p=none" in dl:
            dmarc_policy = "none"

    return {
        "domain": domain,
        "mx_valid": bool(mx_hosts),
        "mx_hosts": mx_hosts[:5],
        "email_provider": email_provider,
        "phone_system": phone_system,
        "has_spf": has_spf,
        "dmarc_policy": dmarc_policy,
        "tech_stack": detected_tools[:20],
        "txt_count": len(txt_records),
    }


async def _fetch_rdap(domain: str, timeout: float = 8.0) -> Optional[dict[str, Any]]:
    """Fetch official JSON domain registration metadata via rdap.org (cached 24h)."""
    url = f"https://rdap.org/domain/{domain}"
    key = make_cache_key("rdap", url)
    cached = cache_get(key)
    if cached:
        return cached["payload"]

    try:
        await get_rate_limiter().wait("rdap")
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=True,
            headers={"Accept": "application/rdap+json, application/json", "User-Agent": "B2BLeadEngine/1.0"},
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return None
            data = resp.json()

        reg_date = None
        exp_date = None
        for ev in data.get("events", []):
            action = (ev.get("eventAction") or "").lower()
            if action == "registration":
                reg_date = ev.get("eventDate")
            elif action == "expiration":
                exp_date = ev.get("eventDate")

        age_years = None
        if reg_date:
            try:
                dt = datetime.fromisoformat(reg_date.replace("Z", "+00:00"))
                age_years = round((datetime.now(timezone.utc) - dt).days / 365.25, 1)
            except Exception:
                pass

        summary = {
            "rdap_url": url,
            "registered_at": reg_date,
            "expires_at": exp_date,
            "domain_age_years": age_years,
            "status": data.get("status", [])[:5],
        }
        cache_set(key, "rdap", url, summary, ttl_seconds=24 * 3600)
        return summary
    except Exception:
        return None


class DNSTechConnector(BaseConnector):
    """Zero-cost DNS/MX/SPF/DMARC + RDAP technology & deliverability enricher."""

    def __init__(self, timeout: float = 10.0):
        super().__init__(api_key=None, timeout=timeout)

    @property
    def source_type(self) -> str:
        return "dns_tech"

    @property
    def provider(self) -> str:
        return "dns_rdap"

    @property
    def role(self) -> ConnectorRole:
        return ConnectorRole.ENRICHMENT

    async def discover(self, query: DiscoveryQuery) -> ConnectorResult:
        return self._make_result(status=ConnectorStatus.UNSUPPORTED)

    async def enrich(self, company_ids: list[int], query: EnrichmentQuery) -> ConnectorResult:
        from ..db import session_scope
        from ..models import Company, SourceRecord

        if not company_ids:
            return self._make_result(status=ConnectorStatus.SUCCESS_EMPTY)

        enriched = 0
        with session_scope() as db:
            companies = db.query(Company).filter(Company.id.in_(company_ids)).all()
            targets = [(c.id, normalize_domain(c.website_domain)) for c in companies]

        for cid, dom in targets:
            if not dom or dom.endswith(".example.com"):
                with session_scope() as db:
                    db.add(
                        SourceRecord(
                            company_id=cid,
                            source_type="enrichment",
                            provider="dns_rdap",
                            source_url=None,
                            retrieved_at=datetime.now(timezone.utc),
                            status="success_empty",
                            error_message="No routable public domain for DNS/RDAP inspection",
                        )
                    )
                continue

            cache_k = make_cache_key("dns_tech", dom)
            cached = cache_get(cache_k)
            if cached:
                payload = cached["payload"]
            else:
                dns_info = await asyncio.to_thread(_sync_dns_inspect, dom)
                rdap_info = await _fetch_rdap(dom, timeout=min(self.timeout, 8.0))
                payload = {**dns_info, "rdap": rdap_info or {}}
                cache_set(cache_k, "dns_rdap", f"dns://{dom}", payload, ttl_seconds=12 * 3600)

            has_signal = bool(payload.get("mx_valid") or payload.get("tech_stack") or payload.get("rdap"))
            if has_signal:
                enriched += 1

            with session_scope() as db:
                db.add(
                    SourceRecord(
                        company_id=cid,
                        source_type="enrichment",
                        provider="dns_rdap",
                        source_url=payload.get("rdap", {}).get("rdap_url") or f"https://rdap.org/domain/{dom}",
                        retrieved_at=datetime.now(timezone.utc),
                        status="success_with_results" if has_signal else "success_empty",
                        raw_payload_json=json.dumps(payload),
                    )
                )

        return self._make_result(
            status=ConnectorStatus.SUCCESS_WITH_RESULTS if enriched else ConnectorStatus.SUCCESS_EMPTY,
            request_meta={"company_ids": company_ids, "enriched": enriched},
        )


_dns_tech_connector: Optional[DNSTechConnector] = None


def get_dns_tech_connector() -> DNSTechConnector:
    global _dns_tech_connector
    if _dns_tech_connector is None:
        _dns_tech_connector = DNSTechConnector()
    return _dns_tech_connector
