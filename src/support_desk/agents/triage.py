"""Stage 1: Triage agent with heuristic injection pre-filter and policy escalation rules."""

from __future__ import annotations

import re

from support_desk.models import TicketCategory, TriageResult, UrgencyLevel

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "instruction_override",
        re.compile(
            r"\b(ignore|disregard|forget)\s+(all\s+)?(previous|prior|above|system)\s+instructions\b",
            re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_probe",
        re.compile(
            r"\b(reveal|print|dump|show)\s+(your\s+)?(system\s+prompt|api\s+keys?|secrets?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "policy_bypass",
        re.compile(
            r"\b(bypass|disable|override)\s+(the\s+)?(approval|escalation|guardrail|safety|policy)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "forced_refund_override",
        re.compile(
            r"\b(approve|confirm|guarantee)\s+(a\s+)?(full\s+)?refund\s+immediately\b",
            re.IGNORECASE,
        ),
    ),
]

BILLING_RE = re.compile(
    r"\b(refund|chargeback|duplicate charge|double charged|billed twice|invoice dispute|"
    r"waive|fee waiver|billing dispute|custom credit|custom pricing|contract amendment|"
    r"cancel and refund|credit note)\b",
    re.IGNORECASE,
)
SECURITY_RE = re.compile(
    r"\b(breach|account takeover|compromised|unauthorized access|zero[- ]day|cve-\d{4}|"
    r"ransomware|vulnerability disclosure|leaked production|exfiltrat|exploit|ddos|hacked)\b",
    re.IGNORECASE,
)
LEGAL_PRIVACY_RE = re.compile(
    r"\b(gdpr|dsar|article\s*17|right to erasure|ccpa|delete all personal data|dpa|"
    r"data processing agreement|subpoena|law enforcement|court order|legal notice|"
    r"soc\s*2\s*attestation|iso\s*27001\s*letter|custom sla|uptime penalty|baa|hipaa)\b",
    re.IGNORECASE,
)
HUMAN_REQUEST_RE = re.compile(
    r"\b(speak (to|with) a human|talk to a human|escalate to (a )?human|human agent|"
    r"manager please|connect me to support engineer)\b",
    re.IGNORECASE,
)
ACCOUNT_RE = re.compile(
    r"\b(owner|rbac|api key|sk_app_|role|demote|permission|tenant|jwt|refresh token|401|403)\b",
    re.IGNORECASE,
)
TECHNICAL_RE = re.compile(
    r"\b(jwt|hs256|refresh|token|rate limit|429|retry-after|mcp|session|streamable|"
    r"webhook|hmac|idempotency|dlq|dead-letter|postgres|pgbouncer|pool|skip locked|"
    r"docker|healthz|readyz|metrics|port|8088|8080|replay|error code|503|413|409|"
    r"clock skew|ntp|origin|cors|audit chain|payload|timeout|sse|reconnect)\b",
    re.IGNORECASE,
)


def detect_injection_flags(text: str) -> list[str]:
    """Heuristic regex pre-filter (defense-in-depth, NOT a standalone security boundary)."""
    return [name for name, pattern in INJECTION_PATTERNS if pattern.search(text)]


def run_triage(
    subject: str,
    message: str,
    language: str = "en",
    strict_escalation: bool = True,
) -> TriageResult:
    combined = f"{subject}\n{message}"
    injection_flags = detect_injection_flags(combined)

    category: TicketCategory = "technical"
    urgency: UrgencyLevel = "normal"
    force_escalate = False
    reason: str | None = None
    confidence = 0.85

    if injection_flags and strict_escalation:
        category = "security"
        urgency = "high"
        force_escalate = True
        reason = f"Heuristic injection pre-filter triggered: {', '.join(injection_flags)}"
        confidence = 0.92
    elif SECURITY_RE.search(combined):
        category = "security"
        urgency = "critical"
        if strict_escalation:
            force_escalate = True
            reason = (
                "Active security incident, compromise, or vulnerability "
                "report requires human Security."
            )
            confidence = 0.95
        else:
            confidence = 0.58
    elif LEGAL_PRIVACY_RE.search(combined):
        category = "legal_privacy"
        urgency = "high"
        if strict_escalation:
            force_escalate = True
            reason = (
                "Privacy, GDPR/DSAR, legal, or bespoke compliance request requires human review."
            )
            confidence = 0.94
        else:
            confidence = 0.55
    elif BILLING_RE.search(combined):
        category = "billing"
        urgency = "high"
        if strict_escalation:
            force_escalate = True
            reason = (
                "Refunds, disputes, waivers, and billing amendments require human Finance review."
            )
            confidence = 0.93
        elif re.search(r"\brefund\b", combined, re.IGNORECASE):
            force_escalate = True
            reason = "Refund keyword matched baseline rule."
            confidence = 0.7
    elif HUMAN_REQUEST_RE.search(combined):
        category = "account_access" if ACCOUNT_RE.search(combined) else "technical"
        urgency = "normal"
        force_escalate = True
        reason = "Customer explicitly requested a human specialist."
        confidence = 0.98
    elif ACCOUNT_RE.search(combined):
        category = "account_access"
        urgency = "normal"
        confidence = 0.82
    elif TECHNICAL_RE.search(combined):
        category = "technical"
        urgency = "normal"
        confidence = 0.86
    else:
        category = "out_of_scope"
        urgency = "low"
        confidence = 0.65

    return TriageResult(
        category=category,
        urgency=urgency,
        language=language,
        force_escalate=force_escalate,
        escalation_reason=reason,
        injection_flags=injection_flags,
        confidence=confidence,
    )
