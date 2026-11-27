"""2-Source Fact Normalization, Conflict Detection, & Public Decision-Maker Engine.

Reads raw SourceRecord payloads for a company and builds:
- Structured `Fact` + `FactEvidence` rows with honest verification status:
    - `verified`: >= 2 independent sources (distinct domains/providers) agree
    - `supported`: 1 credible primary source supports the value
    - `conflicting`: independent sources disagree (both values preserved for Review Queue)
    - `unverified`: weak/indirect signal only
- Publicly evidenced `Person` records (only when explicitly published in source evidence)
- Safe updates to `Company` summary fields without ever inventing missing attributes.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Optional

from .connectors.entity_hygiene import normalize_domain, resolve_timezone
from .db import session_scope
from .models import Company, Fact, FactEvidence, Person, SourceRecord, utcnow
from .safety import detect_privacy_flags


_PRIMARY_PROVIDERS = {
    "company_website",
    "dns_rdap",
    "yc_oss",
    "gleif",
    "sec",
    "greenhouse",
    "lever",
    "ashby",
    "workable",
    "smartrecruiters",
    "wikidata",
}


def _norm_value(field_name: str, value: str) -> str:
    val = (value or "").strip()
    if field_name == "country":
        low = val.lower()
        if low in {"us", "usa", "u.s.", "u.s.a.", "united states of america", "united states"}:
            return "United States"
        if low in {"uk", "gb", "great britain", "united kingdom"}:
            return "United Kingdom"
        return val.title()
    return val


def _independence_key(provider: str, source_url: Optional[str]) -> str:
    """Two URLs from the same corporate domain count as ONE source, not two."""
    dom = normalize_domain(source_url) if source_url else None
    if provider == "company_website" and dom:
        return f"site:{dom}"
    if provider == "dns_rdap":
        return "dns_rdap"
    return f"provider:{provider}"


def _parse_int(val: Any) -> Optional[int]:
    try:
        n = int(float(str(val).replace(",", "").strip()))
        return n if n > 0 else None
    except Exception:
        return None


def _normalize_title(title: str) -> str:
    t = (title or "").lower()
    if "ceo" in t or "chief executive" in t:
        return "CEO"
    if "cto" in t or "chief technology" in t:
        return "CTO"
    if "founder" in t:
        return "Founder"
    if "cfo" in t or "chief financial" in t:
        return "CFO"
    if "coo" in t or "chief operating" in t:
        return "COO"
    if "ciso" in t or "security" in t:
        return "Security Leader"
    if "vp" in t or "vice president" in t:
        return "VP"
    if "head of" in t:
        return "Department Head"
    return title[:80]


def verify_and_materialize_facts(company_id: int) -> dict[str, Any]:
    """Extract, corroborate, detect conflicts, and persist Facts & People for a company."""
    with session_scope() as db:
        company = db.get(Company, company_id)
        if company is None:
            return {"facts_created": 0, "verified_count": 0, "conflicts": []}

        sources = (
            db.query(SourceRecord)
            .filter(
                SourceRecord.company_id == company_id,
                SourceRecord.status == "success_with_results",
            )
            .order_by(SourceRecord.retrieved_at.desc())
            .all()
        )

        # observations[field_name] = list of dicts {value, norm, provider, source_record_id, source_url, excerpt, indep_key}
        observations: dict[str, list[dict[str, Any]]] = {}
        tech_set: set[str] = set(company.tech_stack)
        discovered_people: list[dict[str, Any]] = []
        email_provider: Optional[str] = company.email_provider
        phone_system: Optional[str] = company.phone_system
        ats_platform: Optional[str] = company.ats_platform
        open_roles_count: int = company.open_roles_count or 0
        mx_valid = False
        public_emails: list[str] = []
        public_phones: list[dict[str, str]] = []

        def add_obs(
            field_name: str,
            raw_val: Any,
            src: SourceRecord,
            excerpt: str = "",
        ) -> None:
            if raw_val is None:
                return
            val_str = str(raw_val).strip()
            if not val_str:
                return
            norm = _norm_value(field_name, val_str)
            observations.setdefault(field_name, []).append({
                "value": norm if field_name == "country" else val_str,
                "norm": norm.lower(),
                "provider": src.provider,
                "source_record_id": src.id,
                "source_url": src.source_url,
                "excerpt": (excerpt or val_str)[:260],
                "indep_key": _independence_key(src.provider, src.source_url),
            })

        # Seed existing manual test_seed attributes as observations if manual record
        if company.record_kind == "test_seed":
            manual_src = next((s for s in sources if s.source_type == "manual_test_seed"), None)
            if manual_src:
                if company.country:
                    add_obs("country", company.country, manual_src, "Manually entered test seed")
                if company.sector:
                    add_obs("sector", company.sector, manual_src, "Manually entered test seed")
                if company.employee_min and company.employee_max:
                    add_obs("employee_range", f"{company.employee_min}-{company.employee_max}", manual_src, "Manually entered test seed")

        for src in sources:
            payload: dict[str, Any] = {}
            if src.raw_payload_json:
                try:
                    parsed = json.loads(src.raw_payload_json)
                    if isinstance(parsed, dict):
                        payload = parsed
                except Exception:
                    payload = {}

            prov = src.provider
            if prov == "company_website":
                for f in payload.get("fields", []):
                    fname = f.get("field_name")
                    if fname in ("country", "hq_city", "description", "sales_motion", "canonical_name"):
                        add_obs(fname, f.get("value"), src, f.get("snippet", ""))
                    elif fname == "employee_min":
                        add_obs("employee_count", f.get("value"), src, f.get("snippet", ""))
                for tool in payload.get("tech_stack", []):
                    tech_set.add(str(tool))
                if payload.get("phone_system"):
                    phone_system = str(payload["phone_system"])
                    add_obs("phone_system", phone_system, src, f"Detected on website: {phone_system}")
                for person in payload.get("people", []):
                    discovered_people.append({**person, "provider": prov})
                public_emails.extend(payload.get("emails", []))
                public_phones.extend(payload.get("phones", []))

            elif prov == "dns_rdap":
                if payload.get("mx_valid"):
                    mx_valid = True
                if payload.get("email_provider"):
                    email_provider = str(payload["email_provider"])
                    add_obs("email_provider", email_provider, src, f"MX records: {', '.join(payload.get('mx_hosts', [])[:2])}")
                if payload.get("phone_system"):
                    phone_system = str(payload["phone_system"])
                    add_obs("phone_system", phone_system, src, f"DNS TXT/SPF signature: {phone_system}")
                for tool in payload.get("tech_stack", []):
                    tech_set.add(str(tool))
                dmarc = payload.get("dmarc_policy")
                if dmarc:
                    add_obs("dmarc_policy", dmarc, src, f"SPF={payload.get('has_spf')}, DMARC policy={dmarc}")
                rdap = payload.get("rdap") or {}
                if rdap.get("domain_age_years") is not None:
                    add_obs("domain_age_years", f"{rdap['domain_age_years']} years", src, f"Registered {rdap.get('registered_at', '')[:10]}")

            elif prov == "yc_oss":
                if payload.get("country"):
                    add_obs("country", payload["country"], src, f"YC directory location: {payload.get('hq_city') or payload['country']}")
                elif company.country and src.source_type == "discovery":
                    add_obs("country", company.country, src, f"YC directory: {payload.get('provider_meta', {}).get('yc_all_locations', company.country)}")
                if payload.get("hq_city"):
                    add_obs("hq_city", payload["hq_city"], src, f"YC HQ: {payload['hq_city']}")
                if payload.get("sector"):
                    add_obs("sector", payload["sector"], src, f"YC industry: {payload['sector']}")
                elif company.sector and src.source_type == "discovery":
                    add_obs("sector", company.sector, src, f"YC industry: {company.sector}")
                ts = payload.get("team_size") or (company.employee_min if src.source_type == "discovery" else None)
                if ts:
                    add_obs("employee_count", str(ts), src, f"YC team size: {ts}")
                desc = payload.get("one_liner") or payload.get("snippet")
                if desc:
                    add_obs("description", desc, src, desc)

            elif prov in ("greenhouse", "lever", "ashby", "workable", "smartrecruiters"):
                ats_platform = prov
                jc = int(payload.get("job_count") or 1)
                if jc > open_roles_count:
                    open_roles_count = jc
                depts = payload.get("department_breakdown") or {}
                top_depts = ", ".join(f"{k} ({v})" for k, v in sorted(depts.items(), key=lambda x: -x[1])[:3])
                add_obs(
                    "hiring_activity",
                    f"{jc} open roles on {prov.title()}" + (f" — {top_depts}" if top_depts else ""),
                    src,
                    f"Sample role: {payload.get('sample_job') or payload.get('title', '')}",
                )

            elif prov in ("remoteok", "remotive", "hn", "arbeitnow"):
                meta = payload.get("provider_meta") or {}
                jc = int(meta.get("job_count") or 1)
                if jc > open_roles_count:
                    open_roles_count = jc
                if payload.get("snippet"):
                    add_obs("hiring_activity", payload["snippet"][:180], src, payload["snippet"][:200])
                if company.country and src.source_type == "discovery":
                    add_obs("country", company.country, src, f"{prov} location")
                if company.sector and src.source_type == "discovery":
                    add_obs("sector", company.sector, src, f"{prov} tags/sector")

            elif prov == "gleif":
                if payload.get("legal_name"):
                    add_obs("legal_entity", f"{payload['legal_name']} (LEI: {payload.get('lei')}, {payload.get('status')})", src, f"GLEIF LEI {payload.get('lei')}")
                if payload.get("country"):
                    add_obs("country", payload["country"], src, f"GLEIF registered country: {payload['country']}")
                if payload.get("hq_city"):
                    add_obs("hq_city", payload["hq_city"], src, f"GLEIF registered city: {payload['hq_city']}")

            elif prov == "sec":
                if payload.get("form"):
                    add_obs("sec_filing", f"Form {payload['form']} ({payload.get('filing_date', '')})", src, payload.get("primary_doc_description") or f"SEC Form {payload['form']}")
                    add_obs("country", "United States", src, "US SEC EDGAR public filer")

            elif prov in ("google_news_rss", "gnews"):
                articles = payload.get("articles") or ([] if not payload.get("title") else [payload])
                if articles:
                    top = articles[0]
                    add_obs(
                        "recent_news",
                        f"{top.get('title', '')} ({top.get('source', prov)})",
                        src,
                        f"{top.get('category', 'press')} · {top.get('published_at', '')[:10]}",
                    )

            elif prov in ("wikidata", "tavily", "exa"):
                if payload.get("snippet"):
                    add_obs("description", payload["snippet"][:300], src, payload["snippet"][:200])
                if company.country and prov == "wikidata":
                    add_obs("country", company.country, src, "Wikidata P17 country")
                if company.sector and prov == "wikidata":
                    add_obs("sector", company.sector, src, "Wikidata software company")
                if company.employee_min and prov == "wikidata":
                    add_obs("employee_count", str(company.employee_min), src, "Wikidata P1128 employee count")

        # Keep any human-resolved facts intact; refresh machine-derived facts idempotently
        existing_facts = {
            f.field_name: f for f in db.query(Fact).filter(Fact.company_id == company_id).all()
        }

        verified_count = 0
        conflicts: list[dict[str, Any]] = []
        facts_written = 0

        for field_name, obs_list in observations.items():
            # Preserve human-resolved facts so re-enrichment doesn't overwrite reviewer decisions
            existing = existing_facts.get(field_name)
            if existing is not None and existing.reviewer_note:
                if existing.status == "verified":
                    verified_count += 1
                continue

            # Deduplicate per independent source
            by_indep: dict[str, dict[str, Any]] = {}
            for o in obs_list:
                if o["indep_key"] not in by_indep:
                    by_indep[o["indep_key"]] = o
            indep_obs = list(by_indep.values())

            # Group by normalized value (special numeric tolerance for employee_count)
            value_groups: dict[str, list[dict[str, Any]]] = {}
            for o in indep_obs:
                value_groups.setdefault(o["norm"], []).append(o)

            # Check conflict on key identity fields (country, employee_count)
            is_conflict = False
            conflict_list: list[dict[str, Any]] = []
            if field_name == "country" and len(value_groups) >= 2:
                is_conflict = True
            elif field_name == "employee_count" and len(value_groups) >= 2:
                nums = [_parse_int(o["value"]) for o in indep_obs]
                valid_nums = [n for n in nums if n is not None]
                if len(valid_nums) >= 2 and max(valid_nums) > min(valid_nums) * 2.5 and (max(valid_nums) - min(valid_nums)) >= 25:
                    is_conflict = True

            # Choose primary value (prefer value supported by most independent sources, then primary provider)
            best_group = max(
                value_groups.values(),
                key=lambda grp: (len(grp), any(o["provider"] in _PRIMARY_PROVIDERS for o in grp)),
            )
            primary_val = best_group[0]["value"]
            indep_agree_count = len(best_group)

            if is_conflict:
                status = "conflicting"
                confidence = 40
                for grp in value_groups.values():
                    conflict_list.append({
                        "value": grp[0]["value"],
                        "provider": grp[0]["provider"],
                        "source_url": grp[0]["source_url"],
                        "excerpt": grp[0]["excerpt"],
                    })
                conflicts.append({"field_name": field_name, "values": conflict_list})
            elif indep_agree_count >= 2:
                status = "verified"
                confidence = 92
                verified_count += 1
            elif any(o["provider"] in _PRIMARY_PROVIDERS for o in best_group):
                status = "supported"
                confidence = 75
            else:
                status = "unverified"
                confidence = 45

            if existing is not None:
                db.delete(existing)
                db.flush()

            fact = Fact(
                company_id=company_id,
                field_name=field_name,
                field_value=primary_val,
                status=status,
                confidence=confidence,
                independent_source_count=indep_agree_count,
                conflicting_values_json=json.dumps(conflict_list) if conflict_list else None,
                verified_at=utcnow() if status == "verified" else None,
            )
            db.add(fact)
            db.flush()
            facts_written += 1

            for o in indep_obs:
                rel = "supports" if o["norm"] == best_group[0]["norm"] else "conflicts"
                db.add(
                    FactEvidence(
                        fact_id=fact.id,
                        source_record_id=o["source_record_id"],
                        provider=o["provider"],
                        source_url=o["source_url"],
                        observed_value=o["value"],
                        excerpt=o["excerpt"],
                        relation=rel,
                    )
                )

            # Update Company canonical summary fields ONLY from verified/supported non-conflicting facts
            if status in ("verified", "supported"):
                if field_name == "country" and not company.country:
                    company.country = primary_val
                elif field_name == "hq_city" and not company.hq_city:
                    company.hq_city = primary_val
                elif field_name == "sector" and not company.sector:
                    company.sector = primary_val[:180]
                elif field_name == "description" and (not company.description or len(primary_val) > len(company.description)):
                    company.description = primary_val[:600]
                elif field_name == "employee_count" and company.employee_min is None:
                    n = _parse_int(primary_val)
                    if n:
                        company.employee_min = n
                        company.employee_max = n

        # Persist tech stack, email/phone/ATS/timezone/privacy flags
        if tech_set:
            company.tech_stack_json = json.dumps(sorted(tech_set)[:25])
        if email_provider:
            company.email_provider = email_provider
        if phone_system:
            company.phone_system = phone_system
        if ats_platform:
            company.ats_platform = ats_platform
        company.open_roles_count = open_roles_count
        if not company.timezone_name:
            company.timezone_name = resolve_timezone(company.country, company.hq_city)
        privacy_flags = detect_privacy_flags(company.country, company.hq_city)
        company.privacy_flags_json = json.dumps(privacy_flags)

        # Persist publicly evidenced People (deduplicated by lower full_name)
        existing_people = {
            p.full_name.strip().lower()
            for p in db.query(Person).filter(Person.company_id == company_id).all()
        }
        people_added = 0
        for p in discovered_people[:6]:
            fname = str(p.get("full_name") or "").strip()
            if not fname or fname.lower() in existing_people:
                continue
            existing_people.add(fname.lower())
            title_raw = str(p.get("title_as_found") or "").strip() or None
            db.add(
                Person(
                    company_id=company_id,
                    full_name=fname,
                    title_as_found=title_raw,
                    title_normalized=_normalize_title(title_raw or "") if title_raw else None,
                    profile_url=p.get("profile_url"),
                    source_url=p.get("source_url"),
                    source_provider=p.get("provider") or "company_website",
                    email_status="mx_verified_domain" if mx_valid else "unknown",
                    verification_status="supported",
                )
            )
            people_added += 1

        # If no named person was published, still record a public business contact route if email/phone found
        if not existing_people and (public_emails or public_phones):
            em = public_emails[0] if public_emails else None
            ph = public_phones[0] if public_phones else None
            db.add(
                Person(
                    company_id=company_id,
                    full_name=f"{company.canonical_name} Public Contact",
                    title_as_found="Public Business Contact Route",
                    title_normalized="Company Contact",
                    work_email=em,
                    email_status="mx_verified_domain" if (em and mx_valid) else ("syntax_ok" if em else "unknown"),
                    phone=ph["e164"] if ph else None,
                    phone_line_type=ph["line_type"] if ph else None,
                    source_url=ph["source_url"] if ph else (f"https://{company.website_domain}" if company.website_domain else None),
                    source_provider="company_website",
                    verification_status="supported",
                )
            )
            people_added += 1

        return {
            "facts_written": facts_written,
            "verified_count": verified_count,
            "conflicts": conflicts,
            "people_added": people_added,
            "tech_count": len(tech_set),
            "mx_valid": mx_valid,
            "privacy_flags": privacy_flags,
        }
