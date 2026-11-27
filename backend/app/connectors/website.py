"""Company website primary enrichment connector (robots.txt aware, SSRF-safe, cached).

Extracts AND persists into SourceRecord.raw_payload_json:
- Official description, title, JSON-LD Organization metadata, HQ location, headcount clues
- HTML/Script/Header tech-stack & phone-system signatures
- Outbound ATS career board links (Greenhouse, Lever, Ashby, Workable, SmartRecruiters)
- Publicly listed leadership/founders (JSON-LD Person / founder or explicit About/Team bios)
- Public business contact emails & phone numbers (validated offline with phonenumbers)
- Company social links & RSS feed URLs
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
import phonenumbers
from bs4 import BeautifulSoup

from ..cache import cache_get, cache_set, make_cache_key
from .base import (
    BaseConnector,
    ConnectorResult,
    ConnectorRole,
    ConnectorStatus,
    DiscoveryQuery,
    EnrichmentQuery,
)
from .entity_hygiene import extract_ats_from_text_or_url, normalize_domain


COMMON_PATHS = [
    "/",
    "/about",
    "/about-us",
    "/company",
    "/team",
    "/pricing",
    "/careers",
    "/jobs",
    "/contact",
    "/security",
]

_HTML_TECH_SIGNATURES: list[tuple[str, str, str]] = [
    ("__next_data__", "Next.js", "Frontend"),
    ("webflow", "Webflow", "CMS"),
    ("wp-content", "WordPress", "CMS"),
    ("hs-scripts.com", "HubSpot", "CRM / Marketing"),
    ("js.hsforms.net", "HubSpot", "CRM / Marketing"),
    ("widget.intercom.io", "Intercom", "Support / Messaging"),
    ("js.driftt.com", "Drift", "Sales Chat"),
    ("cdn.segment.com", "Segment", "Analytics"),
    ("posthog", "PostHog", "Product Analytics"),
    ("mixpanel", "Mixpanel", "Product Analytics"),
    ("js.stripe.com", "Stripe", "Payments"),
    ("zdassets.com", "Zendesk", "Support"),
    ("salesforce.com", "Salesforce", "CRM"),
    ("googletagmanager.com", "Google Tag Manager", "Analytics"),
    ("plausible.io", "Plausible", "Analytics"),
    ("sentry.io", "Sentry", "Observability"),
    ("datadoghq", "Datadog", "Observability"),
    ("cloudflare", "Cloudflare", "CDN / Security"),
    ("vercel", "Vercel", "Hosting"),
    ("ringcentral", "RingCentral", "Phone / UCaaS"),
    ("aircall", "Aircall", "Phone / UCaaS"),
    ("dialpad", "Dialpad", "Phone / UCaaS"),
    ("zoom.us", "Zoom", "Phone / UCaaS"),
    ("calendly.com", "Calendly", "Sales Scheduling"),
    ("chilipiper", "Chili Piper", "Sales Routing"),
    ("6sc.co", "6sense", "Intent / ABM"),
    ("clearbit", "Clearbit", "Data Enrichment"),
    ("vanta.com", "Vanta", "Compliance"),
    ("drata.com", "Drata", "Compliance"),
]

_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,12})\b")
_IGNORED_EMAIL_DOMAINS = {"example.com", "sentry.io", "wixpress.com", "w3.org", "schema.org", "googleapis.com"}
_IGNORED_EMAIL_PREFIXES = ("noreply", "no-reply", "donotreply", "mailer-daemon", "postmaster", "privacy", "legal", "abuse")

_EXEC_TITLE_WORDS = (
    "founder", "co-founder", "cofounder", "chief executive", "ceo", "cto", "cfo", "coo", "ciso",
    "vp of", "vice president", "head of", "president", "director of", "managing director",
)


@dataclass
class EnrichedField:
    """A single enriched field with evidence."""
    field_name: str
    value: str
    source_url: str
    snippet: str
    confidence: float


class CompanyWebsiteConnector(BaseConnector):
    """Fetches and extracts structured primary evidence from official company websites."""

    CACHE_TTL = 12 * 3600

    def __init__(
        self,
        timeout: float = 10.0,
        max_pages: int = 5,
        max_retries: int = 1,
        user_agent: str = "B2BLeadEngine/1.0 (+https://github.com/b2b-lead-engine; research@b2bleadengine.local)",
    ):
        super().__init__(api_key=None, timeout=timeout)
        self.max_pages = max_pages
        self.max_retries = max_retries
        self.user_agent = user_agent
        self._client: Optional[httpx.AsyncClient] = None

    @property
    def source_type(self) -> str:
        return "company_website"

    @property
    def provider(self) -> str:
        return "company_website"

    @property
    def role(self) -> ConnectorRole:
        return ConnectorRole.ENRICHMENT

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout),
                headers={
                    "User-Agent": self.user_agent,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9",
                },
                follow_redirects=True,
                max_redirects=5,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _is_safe_url(self, url: str, base_domain: str) -> bool:
        try:
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https"):
                return False
            hostname = (parsed.hostname or "").lower()
            if hostname in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
                return False
            try:
                ip = ipaddress.ip_address(hostname)
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                    return False
            except ValueError:
                pass
            clean_host = hostname[4:] if hostname.startswith("www.") else hostname
            if not (clean_host == base_domain or clean_host.endswith("." + base_domain)):
                return False
            return True
        except Exception:
            return False

    async def _check_robots(self, client: httpx.AsyncClient, base_url: str) -> Optional[RobotFileParser]:
        try:
            resp = await client.get(urljoin(base_url, "/robots.txt"), timeout=4.0)
            if resp.status_code == 200 and resp.text:
                rp = RobotFileParser()
                rp.parse(resp.text.splitlines())
                return rp
        except Exception:
            pass
        return None

    def _extract_json_ld(self, soup: BeautifulSoup) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for script in soup.find_all("script", type="application/ld+json"):
            raw = script.string or script.get_text() or ""
            if not raw.strip():
                continue
            try:
                data = json.loads(raw)
                if isinstance(data, list):
                    results.extend(d for d in data if isinstance(d, dict))
                elif isinstance(data, dict):
                    if isinstance(data.get("@graph"), list):
                        results.extend(d for d in data["@graph"] if isinstance(d, dict))
                    results.append(data)
            except Exception:
                pass
        return results

    def _extract_meta(self, soup: BeautifulSoup, name: str) -> Optional[str]:
        meta = soup.find("meta", attrs={"name": name}) or soup.find("meta", attrs={"property": name})
        if meta and meta.get("content"):
            return str(meta["content"]).strip()[:500]
        return None

    def _extract_page_signals(
        self, soup: BeautifulSoup, raw_html: str, headers: dict[str, str], url: str, domain: str
    ) -> dict[str, Any]:
        fields: list[dict[str, Any]] = []
        tech_stack: list[str] = []
        phone_system: Optional[str] = None
        people: list[dict[str, Any]] = []
        emails: list[str] = []
        phones: list[dict[str, str]] = []
        ats_boards = extract_ats_from_text_or_url(raw_html)
        social_links: dict[str, str] = {}
        rss_url: Optional[str] = None

        # 1. JSON-LD Organization & Person / Founder extraction
        for data in self._extract_json_ld(soup):
            dtype = data.get("@type")
            types = dtype if isinstance(dtype, list) else [dtype]
            if any(t in ("Organization", "Corporation", "LocalBusiness", "SoftwareApplication") for t in types):
                if data.get("name"):
                    fields.append({"field_name": "canonical_name", "value": str(data["name"])[:150], "source_url": url, "snippet": f'JSON-LD name: {data["name"]}', "confidence": 0.9})
                if data.get("description"):
                    desc = str(data["description"]).strip()[:500]
                    fields.append({"field_name": "description", "value": desc, "source_url": url, "snippet": desc[:200], "confidence": 0.85})
                addr = data.get("address")
                if isinstance(addr, dict):
                    if addr.get("addressCountry"):
                        c_val = addr["addressCountry"]
                        if isinstance(c_val, dict):
                            c_val = c_val.get("name")
                        if c_val:
                            fields.append({"field_name": "country", "value": str(c_val), "source_url": url, "snippet": f"JSON-LD addressCountry: {c_val}", "confidence": 0.8})
                    if addr.get("addressLocality"):
                        city_parts = [str(addr.get("addressLocality"))]
                        if addr.get("addressRegion"):
                            city_parts.append(str(addr["addressRegion"]))
                        city_str = ", ".join(city_parts)
                        fields.append({"field_name": "hq_city", "value": city_str, "source_url": url, "snippet": f"JSON-LD HQ: {city_str}", "confidence": 0.8})
                emp = data.get("numberOfEmployees")
                if isinstance(emp, dict):
                    if emp.get("minValue"):
                        fields.append({"field_name": "employee_min", "value": str(emp["minValue"]), "source_url": url, "snippet": f"JSON-LD minEmployees: {emp['minValue']}", "confidence": 0.75})
                    if emp.get("maxValue"):
                        fields.append({"field_name": "employee_max", "value": str(emp["maxValue"]), "source_url": url, "snippet": f"JSON-LD maxEmployees: {emp['maxValue']}", "confidence": 0.75})
                # Founders / employees in JSON-LD
                for key in ("founder", "founders"):
                    founders = data.get(key)
                    if isinstance(founders, dict):
                        founders = [founders]
                    if isinstance(founders, list):
                        for f in founders:
                            if isinstance(f, dict) and f.get("name"):
                                people.append({
                                    "full_name": str(f["name"]).strip(),
                                    "title_as_found": str(f.get("jobTitle") or "Founder").strip(),
                                    "profile_url": f.get("url") or f.get("sameAs"),
                                    "source_url": url,
                                })
            if "Person" in types and data.get("name") and data.get("jobTitle"):
                people.append({
                    "full_name": str(data["name"]).strip(),
                    "title_as_found": str(data["jobTitle"]).strip(),
                    "profile_url": data.get("url"),
                    "source_url": url,
                })

        # 2. Meta description & OG tags
        meta_desc = self._extract_meta(soup, "description") or self._extract_meta(soup, "og:description")
        if meta_desc:
            fields.append({"field_name": "description", "value": meta_desc, "source_url": url, "snippet": meta_desc[:200], "confidence": 0.7})
        og_site = self._extract_meta(soup, "og:site_name")
        if og_site:
            fields.append({"field_name": "canonical_name", "value": og_site, "source_url": url, "snippet": f"og:site_name: {og_site}", "confidence": 0.65})

        # 3. Tech stack & phone-system signatures from HTML + HTTP headers
        combined_sig_text = (raw_html[:60000] + " " + " ".join(f"{k}:{v}" for k, v in headers.items())).lower()
        seen_tech: set[str] = set()
        for sig, label, cat in _HTML_TECH_SIGNATURES:
            if sig in combined_sig_text and label not in seen_tech:
                seen_tech.add(label)
                tech_stack.append(label)
                if cat == "Phone / UCaaS" and phone_system is None:
                    phone_system = label

        # 4. Links: social profiles, RSS feeds, and ATS links
        for link_tag in soup.find_all("link", rel=True, href=True):
            ltype = str(link_tag.get("type") or "").lower()
            if "rss" in ltype or "atom" in ltype:
                rss_url = urljoin(url, str(link_tag["href"]))
                break

        for a in soup.find_all("a", href=True):
            href = str(a["href"]).strip()
            hl = href.lower()
            if "linkedin.com/company/" in hl and "linkedin" not in social_links:
                social_links["linkedin"] = href
            elif "github.com/" in hl and "github" not in social_links and "/blob/" not in hl:
                social_links["github"] = href
            elif ("twitter.com/" in hl or "x.com/" in hl) and "x" not in social_links:
                social_links["x"] = href
            if hl.startswith("mailto:"):
                addr = href[7:].split("?")[0].strip().lower()
                if "@" in addr:
                    emails.append(addr)

        # 5. Text extraction: HQ clues, pricing model, public contact email/phone
        page_text = soup.get_text(separator=" ", strip=True)[:15000]
        if any(p in page_text.lower() for p in ("request a demo", "book a demo", "contact sales", "enterprise plan")):
            fields.append({"field_name": "sales_motion", "value": "B2B Sales-Led / Enterprise", "source_url": url, "snippet": "Website features Request/Book a Demo or Enterprise Sales CTA", "confidence": 0.7})
        elif any(p in page_text.lower() for p in ("start free trial", "sign up free", "self-serve")):
            fields.append({"field_name": "sales_motion", "value": "Product-Led / Self-Serve", "source_url": url, "snippet": "Website offers self-serve free trial", "confidence": 0.7})

        for match in _EMAIL_RE.finditer(page_text):
            em = match.group(1).lower()
            local, _, em_dom = em.partition("@")
            if em_dom in _IGNORED_EMAIL_DOMAINS or any(local.startswith(p) for p in _IGNORED_EMAIL_PREFIXES):
                continue
            if domain in em_dom and em not in emails:
                emails.append(em)

        # Validate any US/international public phone numbers via Google phonenumbers
        for match in phonenumbers.PhoneNumberMatcher(page_text[:6000], "US"):
            num = match.number
            if phonenumbers.is_valid_number(num):
                e164 = phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)
                ntype = phonenumbers.number_type(num)
                type_label = {
                    phonenumbers.PhoneNumberType.MOBILE: "mobile",
                    phonenumbers.PhoneNumberType.FIXED_LINE: "fixed_line",
                    phonenumbers.PhoneNumberType.VOIP: "voip",
                    phonenumbers.PhoneNumberType.TOLL_FREE: "toll_free",
                }.get(ntype, "business")
                if not any(p["e164"] == e164 for p in phones):
                    phones.append({"e164": e164, "line_type": type_label, "source_url": url})
                if len(phones) >= 2:
                    break

        # Location regex (only when JSON-LD didn't supply it)
        for pat in (
            r"headquartered in\s+([A-Z][A-Za-z .]+(?:,\s*[A-Z]{2})?)",
            r"based in\s+([A-Z][A-Za-z .]+(?:,\s*[A-Z]{2})?)",
        ):
            m = re.search(pat, page_text)
            if m:
                loc = m.group(1).strip(" .,")[:60]
                if len(loc) >= 3:
                    fields.append({"field_name": "hq_city", "value": loc, "source_url": url, "snippet": f"Location mention: {m.group(0)}", "confidence": 0.55})
                    break

        # 6. Team/About page structured heading extraction for public leadership
        if any(seg in url.lower() for seg in ("/about", "/team", "/company", "/leadership")):
            for heading in soup.find_all(["h2", "h3", "h4"]):
                name_text = heading.get_text(" ", strip=True)
                if not (2 <= len(name_text.split()) <= 4 and len(name_text) <= 45):
                    continue
                if not all(w[0].isupper() for w in name_text.split() if w.isalpha()):
                    continue
                sib = heading.find_next_sibling(["p", "span", "div"])
                if sib:
                    role_text = sib.get_text(" ", strip=True)[:80]
                    if any(tw in role_text.lower() for tw in _EXEC_TITLE_WORDS):
                        people.append({
                            "full_name": name_text,
                            "title_as_found": role_text,
                            "profile_url": None,
                            "source_url": url,
                        })

        return {
            "fields": fields,
            "tech_stack": tech_stack,
            "phone_system": phone_system,
            "people": people[:8],
            "emails": emails[:5],
            "phones": phones[:2],
            "ats_boards": ats_boards,
            "social_links": social_links,
            "rss_url": rss_url,
            "page_excerpt": page_text[:1200],
        }

    async def enrich(self, company_ids: list[int], query: EnrichmentQuery) -> ConnectorResult:
        from ..db import session_scope
        from ..models import Company, SourceRecord

        request_meta = {"company_ids": company_ids}
        if not company_ids:
            return self._make_result(status=ConnectorStatus.SUCCESS_EMPTY, request_meta=request_meta)

        with session_scope() as db:
            companies = db.query(Company).filter(Company.id.in_(company_ids)).all()
            targets = [(c.id, normalize_domain(c.website_domain)) for c in companies]

        enriched_count = 0
        client = await self._get_client()

        for cid, domain in targets:
            if not domain:
                with session_scope() as db:
                    db.add(SourceRecord(
                        company_id=cid,
                        source_type="enrichment",
                        provider="company_website",
                        source_url=None,
                        retrieved_at=datetime.now(timezone.utc),
                        status="success_empty",
                        error_message="No website domain available",
                    ))
                continue

            if domain.endswith(".example.com"):
                with session_scope() as db:
                    db.add(SourceRecord(
                        company_id=cid,
                        source_type="enrichment",
                        provider="company_website",
                        source_url=f"https://{domain}",
                        retrieved_at=datetime.now(timezone.utc),
                        status="success_empty",
                        error_message="Test fixture domain — skipped live crawl",
                    ))
                continue

            cache_k = make_cache_key("company_website", domain)
            cached = cache_get(cache_k)
            if cached:
                agg = cached["payload"]
            else:
                base_url = f"https://{domain}"
                robots = await self._check_robots(client, base_url)
                agg = {
                    "domain": domain,
                    "pages_crawled": [],
                    "fields": [],
                    "tech_stack": [],
                    "phone_system": None,
                    "people": [],
                    "emails": [],
                    "phones": [],
                    "ats_boards": [],
                    "social_links": {},
                    "rss_url": None,
                    "homepage_excerpt": "",
                }
                seen_field_keys: set[tuple[str, str]] = set()
                seen_people: set[str] = set()
                seen_ats: set[tuple[str, str]] = set()

                pages_ok = 0
                for path in COMMON_PATHS:
                    if pages_ok >= self.max_pages:
                        break
                    target_url = urljoin(base_url, path)
                    if not self._is_safe_url(target_url, domain):
                        continue
                    if robots and not robots.can_fetch(self.user_agent, target_url):
                        continue
                    try:
                        resp = await client.get(target_url)
                        if resp.status_code != 200 or "text/html" not in (resp.headers.get("content-type") or "").lower():
                            continue
                        raw_html = resp.text
                        if "just a moment" in raw_html[:2000].lower() and "cloudflare" in raw_html[:3000].lower():
                            continue
                        soup = BeautifulSoup(raw_html, "html.parser")
                        sig = self._extract_page_signals(soup, raw_html, dict(resp.headers), str(resp.url), domain)
                        agg["pages_crawled"].append(str(resp.url))
                        if path == "/" and sig["page_excerpt"]:
                            agg["homepage_excerpt"] = sig["page_excerpt"]
                        for f in sig["fields"]:
                            fk = (f["field_name"], f["value"])
                            if fk not in seen_field_keys:
                                seen_field_keys.add(fk)
                                agg["fields"].append(f)
                        for t in sig["tech_stack"]:
                            if t not in agg["tech_stack"]:
                                agg["tech_stack"].append(t)
                        if sig["phone_system"] and not agg["phone_system"]:
                            agg["phone_system"] = sig["phone_system"]
                        for p in sig["people"]:
                            pk = p["full_name"].lower()
                            if pk not in seen_people:
                                seen_people.add(pk)
                                agg["people"].append(p)
                        for em in sig["emails"]:
                            if em not in agg["emails"]:
                                agg["emails"].append(em)
                        for ph in sig["phones"]:
                            if not any(x["e164"] == ph["e164"] for x in agg["phones"]):
                                agg["phones"].append(ph)
                        for pair in sig["ats_boards"]:
                            if pair not in seen_ats:
                                seen_ats.add(pair)
                                agg["ats_boards"].append(list(pair))
                        agg["social_links"].update(sig["social_links"])
                        if sig["rss_url"] and not agg["rss_url"]:
                            agg["rss_url"] = sig["rss_url"]
                        pages_ok += 1
                    except Exception:
                        continue

                cache_set(cache_k, "company_website", base_url, agg, ttl_seconds=self.CACHE_TTL)

            has_data = bool(agg.get("pages_crawled"))
            if has_data:
                enriched_count += 1

            with session_scope() as db:
                db.add(
                    SourceRecord(
                        company_id=cid,
                        source_type="enrichment",
                        provider="company_website",
                        source_url=f"https://{domain}",
                        retrieved_at=datetime.now(timezone.utc),
                        raw_payload_json=json.dumps(agg, ensure_ascii=False),
                        status="success_with_results" if has_data else "success_empty",
                        error_message=None if has_data else "Website unreachable, robots-disallowed, or blocked",
                    )
                )

        return self._make_result(
            status=ConnectorStatus.SUCCESS_WITH_RESULTS if enriched_count > 0 else ConnectorStatus.SUCCESS_EMPTY,
            candidates=[],
            request_meta={**request_meta, "enriched": enriched_count},
        )

    async def discover(self, query: DiscoveryQuery) -> ConnectorResult:
        return self._make_result(
            status=ConnectorStatus.UNSUPPORTED,
            candidates=[],
            error_code="unsupported_operation",
            error_message="Company website connector does not support discovery",
        )


_website_connector: Optional[CompanyWebsiteConnector] = None


def get_website_connector() -> CompanyWebsiteConnector:
    global _website_connector
    if _website_connector is None:
        _website_connector = CompanyWebsiteConnector()
    return _website_connector
