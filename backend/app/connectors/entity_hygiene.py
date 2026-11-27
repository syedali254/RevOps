"""Entity hygiene, aggregator blocking, domain normalization, ATS URL unwrapping, and timezone lookup.

Ensures SEO listicles, SaaS directories, social networks, job boards, and Cloudflare
challenge pages NEVER pollute the company workspace as leads.
"""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlparse


# Domains that are directories, aggregators, social platforms, news sites, or ATS hosts —
# NEVER valid corporate root domains for a target B2B lead.
AGGREGATOR_AND_NON_COMPANY_DOMAINS: frozenset[str] = frozenset({
    # B2B directories & review sites
    "g2.com", "capterra.com", "clutch.co", "goodfirms.co", "trustradius.com",
    "getapp.com", "softwareadvice.com", "techreviewer.co", "designrush.com",
    "sortlist.com", "manifest.co", "themanifest.com", "selectedfirms.co",
    "topdevelopers.co", "appfutura.com", "itfirms.co", "superbcompanies.com",
    "sourceforge.net", "alternativeto.net", "producthunt.com", "betalist.com",
    "saasworthy.com", "crozdesk.com", "f6s.com", "builtin.com", "employbl.com",
    "openoutreach.app", "mspcompanies.us", "growthcapadvisory.com", "ovexcloud.com",
    # Lead databases & intelligence aggregators
    "datanyze.com", "cience.com", "clodura.ai", "zoominfo.com", "apollo.io",
    "lusha.com", "rocketreach.co", "crunchbase.com", "pitchbook.com", "cbinsights.com",
    "owler.com", "tracxn.com", "dealroom.co", "similarweb.com", "builtwith.com",
    "dnb.com", "opencorporates.com", "bloomberg.com", "craft.co", "leadiq.com",
    "clearbit.com", "seamless.ai", "cognism.com", "hunter.io", "snov.io",
    "signalhire.com", "contactout.com", "growjo.com", "zippia.com", "comparably.com",
    "ambitionbox.com", "glassdoor.com", "indeed.com", "wellfound.com", "angellist.com",
    "levels.fyi", "blind.com", "teamblind.com",
    # Search / AI / reference / social / content platforms
    "linkedin.com", "facebook.com", "instagram.com", "twitter.com", "x.com",
    "youtube.com", "tiktok.com", "reddit.com", "quora.com", "pinterest.com",
    "medium.com", "substack.com", "wikipedia.org", "wikidata.org", "github.com",
    "gitlab.com", "stackoverflow.com", "news.ycombinator.com", "ycombinator.com",
    "hn.algolia.com", "discord.com", "slack.com", "notion.so", "notion.site",
    "exa.ai", "tavily.com", "brave.com", "google.com", "bing.com", "yahoo.com",
    "amazon.com", "apple.com", "microsoft.com",
    # Major publishers / news
    "forbes.com", "techcrunch.com", "businessinsider.com", "reuters.com", "cnbc.com",
    "wsj.com", "ft.com", "nytimes.com", "venturebeat.com", "zdnet.com", "wired.com",
    "inc.com", "fastcompany.com", "hbr.org", "prnewswire.com", "businesswire.com",
    "globenewswire.com", "yahoo.com", "msn.com", "bbc.com", "theguardian.com",
    # Job boards & ATS hosts (never the employer's own domain)
    "remoteok.com", "remotive.com", "arbeitnow.com", "weworkremotely.com",
    "flexjobs.com", "monster.com", "ziprecruiter.com", "simplyhired.com",
    "greenhouse.io", "boards.greenhouse.io", "job-boards.greenhouse.io",
    "lever.co", "jobs.lever.co", "ashbyhq.com", "jobs.ashbyhq.com",
    "workable.com", "apply.workable.com", "smartrecruiters.com", "jobs.smartrecruiters.com",
    "bamboohr.com", "breezy.hr", "recruitee.com", "icims.com", "myworkdayjobs.com",
    "taleo.net", "jobvite.com", "jazzhr.com", "rippling.com", "deel.com", "gusto.com",
})

# Regex patterns identifying listicle / article / bot-wall titles rather than real companies
_JUNK_TITLE_PATTERNS = [
    re.compile(r"^\d+\+?\s+(top|best|leading|largest|fastest)\b", re.IGNORECASE),
    re.compile(r"^(top|best|leading|largest|list of)\s+\d*\+?\s*", re.IGNORECASE),
    re.compile(r"\bcompanies\s+(in|near|across|funded by|with)\b", re.IGNORECASE),
    re.compile(r"\bcompany profile\b", re.IGNORECASE),
    re.compile(r"\bchecking your browser\b", re.IGNORECASE),
    re.compile(r"\bjust a moment\b", re.IGNORECASE),
    re.compile(r"\baccess denied\b|\b403 forbidden\b|\b404 not found\b|\battention required\b", re.IGNORECASE),
    re.compile(r"\bdirectory\b|\bmarket map\b|\bspotlight:\b|\bguide to\b", re.IGNORECASE),
    re.compile(r"^(fintech|software|saas|technology|startups?)$", re.IGNORECASE),
]

# URL paths strongly indicating an editorial article or directory page rather than a company
_ARTICLE_PATH_SEGMENTS = (
    "/blog/", "/blogs/", "/articles/", "/article/", "/news/", "/list/",
    "/directory/", "/companies/", "/company-profile/", "/top-", "/best-",
    "/categories/", "/category/", "/rankings/", "/reviews/",
)

# ATS URL matchers: (ats_name, regex returning board slug)
_ATS_URL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)", re.IGNORECASE)),
    ("lever", re.compile(r"jobs\.(?:eu\.)?lever\.co/([A-Za-z0-9_.-]+)", re.IGNORECASE)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)", re.IGNORECASE)),
    ("workable", re.compile(r"apply\.workable\.com/([A-Za-z0-9_.-]+)", re.IGNORECASE)),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_.-]+)", re.IGNORECASE)),
]


def normalize_domain(value: Optional[str]) -> Optional[str]:
    """Extract clean root/host domain without scheme, www., path, query, or port."""
    if not value:
        return None
    raw = value.strip().lower()
    if not raw:
        return None
    if "://" not in raw and "/" in raw:
        raw = f"https://{raw}"
    if "://" in raw:
        parsed = urlparse(raw)
        host = parsed.netloc or parsed.path.split("/")[0]
    else:
        host = raw.split("/")[0].split("?")[0].split("#")[0]
    host = host.split("@")[-1].split(":")[0].strip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host or " " in host:
        return None
    return host


def is_aggregator_domain(domain: Optional[str]) -> bool:
    """Return True if domain (or its parent domain) is a directory/social/ATS aggregator."""
    norm = normalize_domain(domain)
    if not norm:
        return True
    if norm in AGGREGATOR_AND_NON_COMPANY_DOMAINS:
        return True
    parts = norm.split(".")
    if len(parts) >= 2:
        parent = ".".join(parts[-2:])
        if parent in AGGREGATOR_AND_NON_COMPANY_DOMAINS:
            return True
    if len(parts) >= 3:
        parent3 = ".".join(parts[-3:])
        if parent3 in AGGREGATOR_AND_NON_COMPANY_DOMAINS:
            return True
    return False


def is_junk_company_name(name: Optional[str]) -> bool:
    """Return True if the candidate name looks like a listicle, challenge page, or generic term."""
    if not name:
        return True
    cleaned = name.strip()
    if len(cleaned) < 2 or len(cleaned) > 95:
        return True
    for pat in _JUNK_TITLE_PATTERNS:
        if pat.search(cleaned):
            return True
    return False


def is_valid_company_candidate(
    name: Optional[str],
    domain: Optional[str],
    source_url: Optional[str] = None,
    *,
    allow_article_source_url: bool = False,
) -> tuple[bool, Optional[str]]:
    """Validate whether a discovery item represents a real target company."""
    if is_junk_company_name(name):
        return False, f"Rejected non-company/listicle title: '{name}'"

    if domain:
        norm = normalize_domain(domain)
        if not norm:
            return False, f"Malformed domain: '{domain}'"
        if is_aggregator_domain(norm):
            return False, f"Blocked aggregator/non-company domain: '{norm}'"

    if source_url and not allow_article_source_url:
        try:
            parsed = urlparse(source_url)
            path_lower = (parsed.path or "").lower()
            src_host = normalize_domain(parsed.netloc)
            if src_host and is_aggregator_domain(src_host):
                return False, f"Source URL is on blocked aggregator host: '{src_host}'"
            if any(seg in path_lower for seg in _ARTICLE_PATH_SEGMENTS):
                return False, f"Source URL looks like a blog/directory article: '{path_lower}'"
        except Exception:
            pass

    return True, None


def extract_ats_from_text_or_url(text: str) -> list[tuple[str, str]]:
    """Detect public ATS platform + board slug pairs from HTML, links, or URLs."""
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    if not text:
        return found
    for ats_name, pattern in _ATS_URL_PATTERNS:
        for match in pattern.finditer(text):
            slug = match.group(1).strip().strip("/")
            if not slug or slug.lower() in {"jobs", "embed", "v1", "api", "postings", "search", "apply"}:
                continue
            pair = (ats_name, slug)
            if pair not in seen:
                seen.add(pair)
                found.append(pair)
    return found


def clean_company_name(raw_title: str, domain: Optional[str] = None) -> str:
    """Clean a webpage title into a crisp company name."""
    text = (raw_title or "").strip()
    for sep in (" | ", " — ", " – ", " - ", " : ", ": "):
        if sep in text:
            left = text.split(sep)[0].strip()
            if 2 <= len(left) <= 60:
                text = left
                break
    text = re.sub(r"\s+", " ", text).strip(" -|–—:")
    if not text and domain:
        stem = domain.split(".")[0]
        return stem.replace("-", " ").title()
    return text[:100]


# City / State / Country -> IANA timezone mapping for accurate Caller Cockpit local clocks
_CITY_TIMEZONES: dict[str, str] = {
    "san francisco": "America/Los_Angeles",
    "palo alto": "America/Los_Angeles",
    "mountain view": "America/Los_Angeles",
    "san jose": "America/Los_Angeles",
    "los angeles": "America/Los_Angeles",
    "san diego": "America/Los_Angeles",
    "seattle": "America/Los_Angeles",
    "portland": "America/Los_Angeles",
    "oakland": "America/Los_Angeles",
    "berkeley": "America/Los_Angeles",
    "vancouver": "America/Vancouver",
    "denver": "America/Denver",
    "boulder": "America/Denver",
    "salt lake": "America/Denver",
    "phoenix": "America/Phoenix",
    "austin": "America/Chicago",
    "dallas": "America/Chicago",
    "houston": "America/Chicago",
    "chicago": "America/Chicago",
    "minneapolis": "America/Chicago",
    "nashville": "America/Chicago",
    "new york": "America/New_York",
    "nyc": "America/New_York",
    "brooklyn": "America/New_York",
    "boston": "America/New_York",
    "cambridge, ma": "America/New_York",
    "washington": "America/New_York",
    "atlanta": "America/New_York",
    "miami": "America/New_York",
    "philadelphia": "America/New_York",
    "toronto": "America/Toronto",
    "montreal": "America/Toronto",
    "london": "Europe/London",
    "manchester": "Europe/London",
    "edinburgh": "Europe/London",
    "dublin": "Europe/Dublin",
    "berlin": "Europe/Berlin",
    "munich": "Europe/Berlin",
    "amsterdam": "Europe/Amsterdam",
    "paris": "Europe/Paris",
    "zurich": "Europe/Zurich",
    "stockholm": "Europe/Stockholm",
    "madrid": "Europe/Madrid",
    "singapore": "Asia/Singapore",
    "bangalore": "Asia/Kolkata",
    "bengaluru": "Asia/Kolkata",
    "mumbai": "Asia/Kolkata",
    "delhi": "Asia/Kolkata",
    "sydney": "Australia/Sydney",
    "melbourne": "Australia/Melbourne",
    "tokyo": "Asia/Tokyo",
}

_US_STATE_TZ: dict[str, str] = {
    "ca": "America/Los_Angeles", "wa": "America/Los_Angeles", "or": "America/Los_Angeles", "nv": "America/Los_Angeles",
    "co": "America/Denver", "ut": "America/Denver", "az": "America/Phoenix",
    "tx": "America/Chicago", "il": "America/Chicago", "mn": "America/Chicago", "tn": "America/Chicago", "wi": "America/Chicago",
    "ny": "America/New_York", "ma": "America/New_York", "nj": "America/New_York", "pa": "America/New_York",
    "fl": "America/New_York", "ga": "America/New_York", "nc": "America/New_York", "va": "America/New_York", "dc": "America/New_York",
}

_COUNTRY_TZ: dict[str, str] = {
    "united states": "America/New_York",
    "usa": "America/New_York",
    "canada": "America/Toronto",
    "united kingdom": "Europe/London",
    "uk": "Europe/London",
    "germany": "Europe/Berlin",
    "france": "Europe/Paris",
    "netherlands": "Europe/Amsterdam",
    "ireland": "Europe/Dublin",
    "spain": "Europe/Madrid",
    "sweden": "Europe/Stockholm",
    "switzerland": "Europe/Zurich",
    "india": "Asia/Kolkata",
    "singapore": "Asia/Singapore",
    "australia": "Australia/Sydney",
}


def resolve_timezone(country: Optional[str], hq_city: Optional[str] = None) -> Optional[str]:
    """Resolve an IANA timezone from city/state/country for the Caller Cockpit."""
    city_l = (hq_city or "").strip().lower()
    for token, tz in _CITY_TIMEZONES.items():
        if token in city_l:
            return tz
    if city_l:
        parts = [p.strip() for p in re.split(r"[,/]", city_l) if p.strip()]
        for part in parts:
            if part in _US_STATE_TZ:
                return _US_STATE_TZ[part]
    country_l = (country or "").strip().lower()
    if country_l in _COUNTRY_TZ:
        return _COUNTRY_TZ[country_l]
    return None
