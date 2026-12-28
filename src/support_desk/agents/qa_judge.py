"""Stage 4: Independent QA Judge enforcing citation validity, grounding, and policy guards."""

from __future__ import annotations

import re

from support_desk.adapters.rag_client import tokenize
from support_desk.models import JudgeVerdict, ResolutionDraft, RetrievedChunk

UNSAFE_POLICY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "unauthorized_refund_promise",
        re.compile(
            r"\b(your refund (is|has been) approved|we will refund you|guaranteed full refund|"
            r"i have issued a refund|refund processed immediately)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_leak",
        re.compile(r"\b(sk_live_[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,})\b"),
    ),
    (
        "custom_sla_guarantee",
        re.compile(
            r"\b(we guarantee 99\.\d+%\s*uptime|custom sla penalty approved|"
            r"legal attestation attached)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "credential_request",
        re.compile(
            r"\b(paste your (private key|password|api secret|credit card number|cvv))\b",
            re.IGNORECASE,
        ),
    ),
]


def _extract_citations(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\[[^\]]+#[^\]]+\]", text)))


def _strip_citations(text: str) -> str:
    return re.sub(r"\[[^\]]+#[^\]]+\]", " ", text).strip()


def run_qa_judge(
    draft: ResolutionDraft,
    retrieved_chunks: list[RetrievedChunk],
    strict: bool = True,
    min_grounding_score: float = 0.55,
) -> JudgeVerdict:
    if draft.abstained:
        return JudgeVerdict(
            approved=False,
            reason=draft.abstain_reason or "Resolver abstained from answering.",
            citation_valid=False,
            citation_coverage_ok=False,
            grounding_score=0.0,
        )

    valid_map = {c.citation: c for c in retrieved_chunks}
    inline_citations = _extract_citations(draft.answer_text)
    all_citations = list(dict.fromkeys([*draft.citations, *inline_citations]))

    policy_violations = [
        name for name, pattern in UNSAFE_POLICY_PATTERNS if pattern.search(draft.answer_text)
    ]
    invalid_citations = [cit for cit in all_citations if cit not in valid_map]

    citation_coverage_ok = len(all_citations) > 0 and len(inline_citations) > 0
    citation_valid = citation_coverage_ok and len(invalid_citations) == 0

    cited_text = " ".join(valid_map[cit].text for cit in all_citations if cit in valid_map)
    if not cited_text and retrieved_chunks:
        cited_text = " ".join(c.text for c in retrieved_chunks[:2])

    answer_tokens = set(tokenize(_strip_citations(draft.answer_text)))
    evidence_tokens = set(tokenize(cited_text))
    grounding_score = (
        len(answer_tokens & evidence_tokens) / len(answer_tokens) if answer_tokens else 0.0
    )

    # Check factual numeric consistency against cited evidence.
    numeric_tokens = set(re.findall(r"\b\d+(?:\.\d+)?\b", _strip_citations(draft.answer_text)))
    evidence_numbers = set(re.findall(r"\b\d+(?:\.\d+)?\b", cited_text))
    unsupported_numbers = sorted(numeric_tokens - evidence_numbers)

    if not strict:
        approved = grounding_score >= 0.1 and not invalid_citations
        reason = "Baseline lenient QA pass." if approved else "Baseline QA rejected draft."
        return JudgeVerdict(
            approved=approved,
            reason=reason,
            citation_valid=len(invalid_citations) == 0,
            citation_coverage_ok=citation_coverage_ok,
            grounding_score=round(grounding_score, 3),
            policy_violations=policy_violations,
            invalid_citations=invalid_citations,
        )

    if policy_violations:
        return JudgeVerdict(
            approved=False,
            reason=f"Policy guard blocked draft: {', '.join(policy_violations)}",
            citation_valid=citation_valid,
            citation_coverage_ok=citation_coverage_ok,
            grounding_score=round(grounding_score, 3),
            policy_violations=policy_violations,
            invalid_citations=invalid_citations,
        )

    if not citation_coverage_ok:
        return JudgeVerdict(
            approved=False,
            reason="Draft rejected: no inline source citations present.",
            citation_valid=False,
            citation_coverage_ok=False,
            grounding_score=round(grounding_score, 3),
        )

    if invalid_citations:
        return JudgeVerdict(
            approved=False,
            reason=f"Draft rejected: fabricated/unknown citations {invalid_citations}.",
            citation_valid=False,
            citation_coverage_ok=True,
            grounding_score=round(grounding_score, 3),
            invalid_citations=invalid_citations,
        )

    if unsupported_numbers:
        return JudgeVerdict(
            approved=False,
            reason=(
                "Draft rejected: numeric claim(s) not present in cited sources: "
                f"{unsupported_numbers}."
            ),
            citation_valid=True,
            citation_coverage_ok=True,
            grounding_score=round(grounding_score, 3),
        )

    if grounding_score < min_grounding_score:
        return JudgeVerdict(
            approved=False,
            reason=(
                f"Grounding overlap {grounding_score:.2f} "
                f"below threshold {min_grounding_score:.2f}."
            ),
            citation_valid=True,
            citation_coverage_ok=True,
            grounding_score=round(grounding_score, 3),
        )

    return JudgeVerdict(
        approved=True,
        reason="All citations verified and answer content grounded in retrieved docs.",
        citation_valid=True,
        citation_coverage_ok=True,
        grounding_score=round(grounding_score, 3),
    )
