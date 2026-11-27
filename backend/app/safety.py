"""Global dry-run / no-send guard, DNC suppression enforcement, and privacy checks.

The prototype never delivers a message to a real person. This module is the
single place where that is enforced: every channel's send function raises
SendNotPermittedError instead of transmitting anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Optional

from .config import get_settings


class Channel(StrEnum):
    EMAIL = "email"
    SMS = "sms"
    LINKEDIN = "linkedin"
    SOCIAL = "social"
    WEBSITE_FORM = "website_form"


class SendNotPermittedError(RuntimeError):
    """Raised whenever code attempts a real outbound message."""


# Strict privacy jurisdictions requiring extra compliance review before any live outreach
EU_UK_COUNTRIES = {
    "united kingdom", "uk", "england", "scotland", "wales",
    "germany", "france", "netherlands", "spain", "italy", "ireland", "sweden",
    "denmark", "norway", "finland", "belgium", "austria", "poland", "portugal",
    "czech republic", "czechia", "switzerland", "european union", "eu",
}


@dataclass(frozen=True)
class DryRunDecision:
    """Result of the safety evaluation. Never performs I/O."""

    channel: str
    would_send: bool  # always False while DRY_RUN is on
    result: str  # "BLOCKED" | "WOULD PASS"
    reason: str
    dry_run: bool
    checks: list[dict[str, Any]] = field(default_factory=list)


def is_dry_run() -> bool:
    return get_settings().dry_run


def describe_safety() -> dict:
    """Report the safety state for /health and the UI banner."""
    settings = get_settings()
    return {
        "dry_run": settings.dry_run,
        "messages_sent": 0,
        "send_implemented": False,
        "banner": "DRY RUN — NO MESSAGES SENT",
        "detail": (
            "No email, SMS, LinkedIn/social or website-form message can be sent "
            "from this build. Send functions raise SendNotPermittedError."
        ),
    }


def normalize_suppression_value(entity_type: str, value: str) -> str:
    cleaned = (value or "").strip().lower()
    if entity_type == "domain":
        cleaned = cleaned.removeprefix("https://").removeprefix("http://")
        cleaned = cleaned.split("/")[0].split("?")[0].removeprefix("www.")
    elif entity_type == "phone":
        cleaned = "".join(ch for ch in cleaned if ch.isdigit() or ch == "+")
    return cleaned


def check_suppression(
    *,
    domain: Optional[str] = None,
    company_name: Optional[str] = None,
    email: Optional[str] = None,
    phone: Optional[str] = None,
) -> list[str]:
    """Check the global SQLite suppression_list across all identifiers."""
    from .db import session_scope
    from .models import SuppressionEntry

    candidates: list[tuple[str, str]] = []
    if domain:
        candidates.append(("domain", normalize_suppression_value("domain", domain)))
    if company_name:
        candidates.append(("company", normalize_suppression_value("company", company_name)))
    if email:
        norm_email = normalize_suppression_value("email", email)
        candidates.append(("email", norm_email))
        if "@" in norm_email:
            candidates.append(("domain", norm_email.split("@", 1)[1]))
    if phone:
        candidates.append(("phone", normalize_suppression_value("phone", phone)))

    if not candidates:
        return []

    reasons: list[str] = []
    try:
        with session_scope() as db:
            entries = db.query(SuppressionEntry).all()
            for entry in entries:
                for etype, val in candidates:
                    if not val:
                        continue
                    if entry.entity_type == etype and entry.normalized_value == val:
                        reasons.append(f"Global DNC match ({etype}: {val}) — {entry.reason}")
    except Exception:
        pass
    return reasons


def detect_privacy_flags(country: Optional[str], hq_city: Optional[str] = None) -> list[str]:
    """Identify strict privacy regimes (GDPR/UK-GDPR, CCPA/CPRA) for caller awareness."""
    flags: list[str] = []
    c = (country or "").strip().lower()
    city = (hq_city or "").strip().lower()
    if c in EU_UK_COUNTRIES:
        flags.append("GDPR / UK-GDPR: Legitimate interest & strict opt-out documentation required")
    if any(tok in city for tok in ("san francisco", "los angeles", "san jose", "san diego", "palo alto", "mountain view", ", ca", "california")):
        flags.append("CCPA / CPRA (California): Business contact deletion/opt-out rights apply")
    return flags


def evaluate_outreach(
    channel: Channel | str,
    *,
    approved: bool = False,
    dnc_reasons: Optional[list[str]] = None,
    has_consent: bool = False,
    has_opt_out_footer: bool = True,
    domain: Optional[str] = None,
    company_name: Optional[str] = None,
    email: Optional[str] = None,
    phone: Optional[str] = None,
) -> DryRunDecision:
    """Dry-run safety evaluation: reports granular checks and verdict, sends nothing."""
    channel = Channel(channel)
    checks: list[dict[str, Any]] = []

    # 1. Global DNC / suppression check
    all_dnc = list(dnc_reasons or [])
    if domain or company_name or email or phone:
        all_dnc.extend(
            check_suppression(domain=domain, company_name=company_name, email=email, phone=phone)
        )
    if all_dnc:
        checks.append({"check": "global_dnc", "status": "BLOCKED", "detail": "; ".join(all_dnc)})
        return DryRunDecision(
            channel=str(channel),
            would_send=False,
            result="BLOCKED",
            reason=f"Blocked by global Do-Not-Contact suppression: {all_dnc[0]}",
            dry_run=is_dry_run(),
            checks=checks,
        )
    checks.append({"check": "global_dnc", "status": "PASS", "detail": "Not on global suppression list."})

    # 2. Human approval gate
    if not approved:
        checks.append({"check": "human_approval", "status": "BLOCKED", "detail": "Human approval required before release."})
        return DryRunDecision(
            channel=str(channel),
            would_send=False,
            result="BLOCKED",
            reason="Human approval is missing for this draft.",
            dry_run=is_dry_run(),
            checks=checks,
        )
    checks.append({"check": "human_approval", "status": "PASS", "detail": "Draft approved by human reviewer."})

    # 3. Channel-specific compliance checks
    if channel == Channel.SMS and not has_consent:
        checks.append({
            "check": "sms_consent_10dlc",
            "status": "BLOCKED",
            "detail": "SMS requires explicit prior consent & registered 10DLC campaign (stub only).",
        })
        return DryRunDecision(
            channel=str(channel),
            would_send=False,
            result="BLOCKED",
            reason="SMS is disabled without documented consent and registered 10DLC setup.",
            dry_run=is_dry_run(),
            checks=checks,
        )
    elif channel == Channel.LINKEDIN:
        checks.append({
            "check": "platform_terms",
            "status": "PASS",
            "detail": "Human-operated LinkedIn copy only — zero automated browser or API posting.",
        })
    elif channel == Channel.EMAIL:
        checks.append({
            "check": "can_spam_footer",
            "status": "PASS" if has_opt_out_footer else "WARN",
            "detail": "Opt-out language present." if has_opt_out_footer else "Add physical address & opt-out before live pilot.",
        })

    # 4. Global DRY_RUN hard stop
    if is_dry_run():
        checks.append({
            "check": "dry_run_guard",
            "status": "BLOCKED",
            "detail": "DRY_RUN=true enforced in backend — preview only, zero network transmission.",
        })
        return DryRunDecision(
            channel=str(channel),
            would_send=False,
            result="BLOCKED",
            reason="Dry-run mode: this build is not permitted to send messages.",
            dry_run=True,
            checks=checks,
        )

    return DryRunDecision(
        channel=str(channel),
        would_send=False,
        result="BLOCKED",
        reason="No send provider is implemented in the prototype.",
        dry_run=is_dry_run(),
        checks=checks,
    )


def _blocked(channel: Channel, attempted_action: str) -> SendNotPermittedError:
    return SendNotPermittedError(
        f"Send blocked by the dry-run guard: attempted '{attempted_action}' on channel "
        f"'{channel}'. This build never delivers messages."
    )


def send_email(*_args, **_kwargs) -> None:
    raise _blocked(Channel.EMAIL, "send_email")


def send_sms(*_args, **_kwargs) -> None:
    raise _blocked(Channel.SMS, "send_sms")


def send_linkedin_message(*_args, **_kwargs) -> None:
    raise _blocked(Channel.LINKEDIN, "send_linkedin_message")


def send_social_message(*_args, **_kwargs) -> None:
    raise _blocked(Channel.SOCIAL, "send_social_message")


def submit_website_form(*_args, **_kwargs) -> None:
    raise _blocked(Channel.WEBSITE_FORM, "submit_website_form")


# Single registry so nothing can quietly bypass the guard.
SEND_FUNCTIONS = {
    Channel.EMAIL: send_email,
    Channel.SMS: send_sms,
    Channel.LINKEDIN: send_linkedin_message,
    Channel.SOCIAL: send_social_message,
    Channel.WEBSITE_FORM: submit_website_form,
}


def get_sender(channel: Channel | str):
    """Return the guarded sender for a channel. The returned callable always raises."""
    return SEND_FUNCTIONS[Channel(channel)]
