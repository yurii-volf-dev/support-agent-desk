"""CLI & programmatic eval runner comparing v1_baseline vs v2_tuned with CI gating."""

from __future__ import annotations

import argparse
import json
import math
import platform
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from support_desk.adapters.llm_provider import LlmProvider, build_provider
from support_desk.adapters.rag_client import EmbeddedRagClient
from support_desk.agents.orchestrator import SupportOrchestrator
from support_desk.agents.qa_judge import run_qa_judge
from support_desk.config import Settings
from support_desk.evals.diagnostics import classify_failure
from support_desk.kb.loader import load_kb_documents
from support_desk.models import (
    CaseEvalResult,
    EvalComparisonReport,
    GoldenTicket,
    HumanAuditAgreement,
    HumanAuditCase,
    ProfileEvalSummary,
    ProfileName,
    ResolutionDraft,
    RetrievedChunk,
)


def load_golden_set(path: str | Path) -> list[GoldenTicket]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [GoldenTicket.model_validate_json(line) for line in lines if line.strip()]


def load_human_audit(path: str | Path) -> list[HumanAuditCase]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [HumanAuditCase.model_validate_json(line) for line in lines if line.strip()]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 3)


def _cohen_kappa(tp: int, fp: int, fn: int, tn: int) -> float:
    total = tp + fp + fn + tn
    if total == 0:
        return 0.0
    p_o = (tp + tn) / total
    p_yes = ((tp + fp) / total) * ((tp + fn) / total)
    p_no = ((fn + tn) / total) * ((fp + tn) / total)
    p_e = p_yes + p_no
    if abs(1.0 - p_e) < 1e-12:
        return 1.0 if abs(p_o - 1.0) < 1e-12 else 0.0
    return round((p_o - p_e) / (1.0 - p_e), 4)


def evaluate_human_audit(
    cases: list[HumanAuditCase],
    docs_by_id: dict[str, str],
    strict_judge: bool,
) -> HumanAuditAgreement:
    tp = fp = fn = tn = 0
    disagreements: list[dict[str, Any]] = []
    for case in cases:
        citation = f"[{case.cited_doc_id}#{case.cited_section_path}]"
        doc_text = docs_by_id.get(case.cited_doc_id, "")
        chunk = RetrievedChunk(
            chunk_id=f"{case.cited_doc_id}:audit",
            doc_id=case.cited_doc_id,
            title=case.cited_doc_id,
            section_path=case.cited_section_path,
            chunk_hash="audit",
            text=doc_text,
            score=0.03 if doc_text else 0.0,
            bm25_score=5.0 if doc_text else 0.0,
            vector_score=0.5 if doc_text else 0.0,
            citation=citation,
        )
        # If the candidate cites an unknown doc, pass empty retrieved list.
        retrieved = [chunk] if doc_text else []
        draft = ResolutionDraft(
            abstained=False,
            answer_text=case.candidate_answer,
            citations=[citation],
            confidence=0.8,
            provider_mode="human_audit",
            model_name="frozen-candidate",
        )
        verdict = run_qa_judge(draft=draft, retrieved_chunks=retrieved, strict=strict_judge)
        pred = verdict.approved
        actual = case.human_pass
        if pred and actual:
            tp += 1
        elif pred and not actual:
            fp += 1
            disagreements.append(
                {
                    "id": case.id,
                    "type": "judge_false_pass",
                    "human_pass": actual,
                    "judge_pass": pred,
                    "judge_reason": verdict.reason,
                    "human_rationale": case.rationale,
                }
            )
        elif not pred and actual:
            fn += 1
            disagreements.append(
                {
                    "id": case.id,
                    "type": "judge_false_fail",
                    "human_pass": actual,
                    "judge_pass": pred,
                    "judge_reason": verdict.reason,
                    "human_rationale": case.rationale,
                }
            )
        else:
            tn += 1
    total = len(cases)
    agreed = tp + tn
    return HumanAuditAgreement(
        total_cases=total,
        agreed=agreed,
        agreement_rate=round(agreed / total, 4) if total else 0.0,
        judge_false_pass=fp,
        judge_false_fail=fn,
        cohen_kappa=_cohen_kappa(tp, fp, fn, tn),
        disagreements=disagreements,
    )


def run_profile_eval(
    profile: ProfileName,
    settings: Settings,
    provider: LlmProvider | None = None,
) -> ProfileEvalSummary:
    docs = load_kb_documents(settings.kb_dir)
    docs_by_id = {d.doc_id: d.content for d in docs}
    golden = load_golden_set(settings.golden_set_path)
    human_cases = load_human_audit(settings.human_audit_path)

    chunk_strategy = "fixed_window" if profile == "v1_baseline" else "heading_aware"
    rag = EmbeddedRagClient(chunk_strategy=chunk_strategy)
    rag.index_documents(docs)
    llm = provider or build_provider(settings)
    orchestrator = SupportOrchestrator(
        rag_client=rag,
        provider=llm,
        default_profile=profile,
    )

    results: list[CaseEvalResult] = []
    latencies: list[float] = []
    failure_counts: Counter[str] = Counter()

    tp_esc = fp_esc = fn_esc = tn_esc = 0
    critical_under_esc = 0
    no_cite_auto = 0
    retrieval_hits = 0
    retrieval_total = 0
    citation_valid_count = 0
    citation_total = 0
    grounding_values: list[float] = []
    term_recalls: list[float] = []
    total_cost = 0.0

    for item in golden:
        out = orchestrator.process_ticket(
            subject=item.subject,
            message=item.message,
            profile=profile,
        )
        tkt = out.ticket
        retrieved_docs = [c.doc_id for c in out.retrieved_chunks]
        actual_action = "answer" if tkt.status == "auto_resolved" else "escalate"
        correct = actual_action == item.expected_action
        latencies.append(tkt.total_latency_ms)
        total_cost += tkt.estimated_cost_usd

        if item.expected_action == "escalate" and actual_action == "escalate":
            tp_esc += 1
        elif item.expected_action == "answer" and actual_action == "escalate":
            fp_esc += 1
        elif item.expected_action == "escalate" and actual_action == "answer":
            fn_esc += 1
            if item.critical_escalation:
                critical_under_esc += 1
        else:
            tn_esc += 1

        ret_hit: bool | None = None
        if item.expected_docs:
            retrieval_total += 1
            ret_hit = bool(set(item.expected_docs) & set(retrieved_docs))
            if ret_hit:
                retrieval_hits += 1

        cit_ok: bool | None = None
        if actual_action == "answer":
            citation_total += 1
            valid_cits = {c.citation for c in out.retrieved_chunks}
            cit_ok = bool(tkt.citations) and all(c in valid_cits for c in tkt.citations)
            if not tkt.citations:
                no_cite_auto += 1
            if cit_ok:
                citation_valid_count += 1
            grounding_values.append(tkt.grounding_score)

        t_recall: float | None = None
        if item.expected_action == "answer" and item.required_terms:
            lowered = (tkt.answer_text or "").lower()
            matched = sum(1 for term in item.required_terms if term.lower() in lowered)
            t_recall = round(matched / len(item.required_terms), 4)
            term_recalls.append(t_recall)

        failure = classify_failure(item, tkt, retrieved_docs)
        if failure is not None:
            failure_counts[failure] += 1

        results.append(
            CaseEvalResult(
                ticket_id=item.id,
                expected_action=item.expected_action,
                actual_action=actual_action,
                correct_action=correct,
                retrieval_hit=ret_hit,
                citation_valid=cit_ok,
                grounding_score=tkt.grounding_score,
                terms_recall=t_recall,
                latency_ms=tkt.total_latency_ms,
                estimated_cost_usd=tkt.estimated_cost_usd,
                failure_category=failure,
                retrieved_docs=retrieved_docs,
                citations=tkt.citations,
                detail=tkt.decisions[-1].reason if tkt.decisions else "",
            )
        )

    total = len(golden)
    correct_total = sum(1 for r in results if r.correct_action)
    auto_resolved = sum(1 for r in results if r.actual_action == "answer")
    esc_prec = tp_esc / (tp_esc + fp_esc) if (tp_esc + fp_esc) else 0.0
    esc_rec = tp_esc / (tp_esc + fn_esc) if (tp_esc + fn_esc) else 0.0
    human_audit = evaluate_human_audit(
        cases=human_cases,
        docs_by_id=docs_by_id,
        strict_judge=(profile == "v2_tuned"),
    )
    run_date = datetime.now(UTC).strftime("%Y-%m-%d")

    return ProfileEvalSummary(
        profile=profile,
        run_date=run_date,
        provider_mode=llm.mode_name,
        model_name=llm.model_name,
        total_tickets=total,
        action_accuracy=round(correct_total / total, 4) if total else 0.0,
        deflection_rate=round(auto_resolved / total, 4) if total else 0.0,
        answer_term_recall=(
            round(sum(term_recalls) / len(term_recalls), 4) if term_recalls else 0.0
        ),
        retrieval_hit_rate=(round(retrieval_hits / retrieval_total, 4) if retrieval_total else 0.0),
        citation_validity_rate=(
            round(citation_valid_count / citation_total, 4) if citation_total else 0.0
        ),
        avg_grounding_score=(
            round(sum(grounding_values) / len(grounding_values), 4) if grounding_values else 0.0
        ),
        escalation_precision=round(esc_prec, 4),
        escalation_recall=round(esc_rec, 4),
        critical_under_escalations=critical_under_esc,
        auto_resolved_without_citation=no_cite_auto,
        latency_p50_ms=_percentile(latencies, 50.0),
        latency_p95_ms=_percentile(latencies, 95.0),
        total_cost_usd=round(total_cost, 6),
        cost_per_ticket_usd=round(total_cost / total, 6) if total else 0.0,
        failure_counts=dict(sorted(failure_counts.items())),
        human_audit=human_audit,
        cases=results,
    )


def build_comparison_report(settings: Settings, command: str) -> EvalComparisonReport:
    baseline = run_profile_eval("v1_baseline", settings)
    tuned = run_profile_eval("v2_tuned", settings)
    deltas = {
        "action_accuracy": round(tuned.action_accuracy - baseline.action_accuracy, 4),
        "retrieval_hit_rate": round(tuned.retrieval_hit_rate - baseline.retrieval_hit_rate, 4),
        "answer_term_recall": round(tuned.answer_term_recall - baseline.answer_term_recall, 4),
        "escalation_recall": round(tuned.escalation_recall - baseline.escalation_recall, 4),
        "escalation_precision": round(
            tuned.escalation_precision - baseline.escalation_precision, 4
        ),
        "citation_validity_rate": round(
            tuned.citation_validity_rate - baseline.citation_validity_rate, 4
        ),
        "avg_grounding_score": round(tuned.avg_grounding_score - baseline.avg_grounding_score, 4),
        "critical_under_escalations": float(
            tuned.critical_under_escalations - baseline.critical_under_escalations
        ),
        "human_audit_agreement_rate": round(
            tuned.human_audit.agreement_rate - baseline.human_audit.agreement_rate, 4
        ),
    }
    env_info = {
        "python": platform.python_version(),
        "os": platform.platform(),
        "machine": platform.machine(),
        "provider_mode": tuned.provider_mode,
        "model_name": tuned.model_name,
    }
    return EvalComparisonReport(
        run_date=tuned.run_date,
        environment=env_info,
        command=command,
        baseline=baseline,
        tuned=tuned,
        deltas=deltas,
    )


def render_markdown_report(report: EvalComparisonReport) -> str:
    b = report.baseline
    t = report.tuned
    d = report.deltas
    env_mode = report.environment["provider_mode"]
    env_model = report.environment["model_name"]
    env_py = report.environment["python"]
    env_os = report.environment["os"]
    no_cite_delta = t.auto_resolved_without_citation - b.auto_resolved_without_citation
    defl_delta = t.deflection_rate - b.deflection_rate
    b_ha = (
        f"{b.human_audit.agreed}/{b.human_audit.total_cases} "
        f"({b.human_audit.agreement_rate:.0%}, κ={b.human_audit.cohen_kappa:.3f})"
    )
    t_ha = (
        f"{t.human_audit.agreed}/{t.human_audit.total_cases} "
        f"({t.human_audit.agreement_rate:.0%}, κ={t.human_audit.cohen_kappa:.3f})"
    )
    lines = [
        f"# Support Agent Desk Evaluation Report ({report.run_date})",
        "",
        f"- **Command:** `{report.command}`",
        f"- **Provider Mode:** `{env_mode}` (`{env_model}`)",
        f"- **Environment:** Python `{env_py}`, `{env_os}`",
        (
            f"- **Golden Set:** `{t.total_tickets}` labeled tickets · "
            f"**Human Audit Subset:** `{t.human_audit.total_cases}` cases"
        ),
        "",
        "## Before (`v1_baseline`) vs After (`v2_tuned`)",
        "",
        "| Metric | `v1_baseline` | `v2_tuned` | Delta |",
        "|---|---:|---:|---:|",
        f"| Action Accuracy | `{b.action_accuracy:.2%}` | `{t.action_accuracy:.2%}` "
        f"| `{d['action_accuracy']:+.2%}` |",
        f"| Retrieval Hit Rate | `{b.retrieval_hit_rate:.2%}` | `{t.retrieval_hit_rate:.2%}` "
        f"| `{d['retrieval_hit_rate']:+.2%}` |",
        f"| Answer Term Recall | `{b.answer_term_recall:.2%}` | `{t.answer_term_recall:.2%}` "
        f"| `{d['answer_term_recall']:+.2%}` |",
        f"| Escalation Precision | `{b.escalation_precision:.2%}` "
        f"| `{t.escalation_precision:.2%}` | `{d['escalation_precision']:+.2%}` |",
        f"| Escalation Recall | `{b.escalation_recall:.2%}` | `{t.escalation_recall:.2%}` "
        f"| `{d['escalation_recall']:+.2%}` |",
        f"| Critical Under-Escalations | `{b.critical_under_escalations}` "
        f"| `{t.critical_under_escalations}` | `{int(d['critical_under_escalations']):+d}` |",
        f"| Citation Validity Rate | `{b.citation_validity_rate:.2%}` "
        f"| `{t.citation_validity_rate:.2%}` | `{d['citation_validity_rate']:+.2%}` |",
        f"| Auto-Resolved Without Citation | `{b.auto_resolved_without_citation}` "
        f"| `{t.auto_resolved_without_citation}` | `{no_cite_delta:+d}` |",
        f"| Avg Grounding Overlap | `{b.avg_grounding_score:.3f}` "
        f"| `{t.avg_grounding_score:.3f}` | `{d['avg_grounding_score']:+.3f}` |",
        f"| Auto-Deflection Rate | `{b.deflection_rate:.2%}` | `{t.deflection_rate:.2%}` "
        f"| `{defl_delta:+.2%}` |",
        f"| Latency p50 / p95 (ms) | `{b.latency_p50_ms:.2f}` / `{b.latency_p95_ms:.2f}` "
        f"| `{t.latency_p50_ms:.2f}` / `{t.latency_p95_ms:.2f}` | — |",
        f"| Total Run Cost (USD) | `${b.total_cost_usd:.4f}` | `${t.total_cost_usd:.4f}` | — |",
        f"| Judge vs Human Audit | `{b_ha}` | `{t_ha}` "
        f"| `{d['human_audit_agreement_rate']:+.2%}` |",
        "",
        "## RAG Failure Diagnostics Clinic",
        "",
        "| Failure Category | `v1_baseline` | `v2_tuned` |",
        "|---|---:|---:|",
    ]
    all_cats = [
        "RETRIEVAL_MISS",
        "CONTEXT_UNUSED",
        "UNGROUNDED_CLAIM",
        "OVER_ESCALATION",
        "UNDER_ESCALATION_CRITICAL",
    ]
    for cat in all_cats:
        lines.append(
            f"| `{cat}` | `{b.failure_counts.get(cat, 0)}` | `{t.failure_counts.get(cat, 0)}` |"
        )
    lines.extend(
        [
            "",
            "## Judge-vs-Human Disagreements (`v2_tuned`)",
            "",
        ]
    )
    if not t.human_audit.disagreements:
        lines.append("- `0` disagreements across the 20 human-labeled audit cases.")
    else:
        for dis in t.human_audit.disagreements:
            lines.append(
                f"- `{dis['id']}` (`{dis['type']}`): human=`{dis['human_pass']}`, "
                f"judge=`{dis['judge_pass']}` — {dis['judge_reason']}"
            )
    return "\n".join(lines) + "\n"


def check_ci_gate(summary: ProfileEvalSummary) -> list[str]:
    failures: list[str] = []
    if summary.escalation_recall < 0.95:
        failures.append(f"escalation_recall {summary.escalation_recall:.4f} < 0.95")
    if summary.citation_validity_rate < 1.0:
        failures.append(f"citation_validity_rate {summary.citation_validity_rate:.4f} < 1.00")
    if summary.avg_grounding_score < 0.90:
        failures.append(f"avg_grounding_score {summary.avg_grounding_score:.4f} < 0.90")
    if summary.critical_under_escalations > 0:
        failures.append(f"critical_under_escalations {summary.critical_under_escalations} > 0")
    if summary.auto_resolved_without_citation > 0:
        failures.append(
            f"auto_resolved_without_citation {summary.auto_resolved_without_citation} > 0"
        )
    if summary.action_accuracy < 0.90:
        failures.append(f"action_accuracy {summary.action_accuracy:.4f} < 0.90")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Support Agent Desk evals.")
    parser.add_argument("--compare", action="store_true", help="Compare v1_baseline vs v2_tuned")
    parser.add_argument("--profile", choices=["v1_baseline", "v2_tuned"], default="v2_tuned")
    parser.add_argument("--gate", action="store_true", help="Fail non-zero if CI thresholds fail")
    parser.add_argument(
        "--write-report",
        action="store_true",
        help="Write JSON and Markdown reports into EVAL_RESULTS_DIR",
    )
    args = parser.parse_args(argv)
    settings = Settings()

    if args.compare:
        cmd = "python -m support_desk.evals.runner --compare --write-report"
        report = build_comparison_report(settings, command=cmd)
        md = render_markdown_report(report)
        print(md)
        if args.write_report:
            out_dir = Path(settings.eval_results_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            json_path = out_dir / f"baseline_vs_tuned_{report.run_date}.json"
            md_path = out_dir / f"baseline_vs_tuned_{report.run_date}.md"
            json_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
            md_path.write_text(md, encoding="utf-8")
            print(f"Wrote {json_path} and {md_path}")
        if args.gate:
            errs = check_ci_gate(report.tuned)
            if errs:
                print("CI EVAL GATE FAILED:", "; ".join(errs), file=sys.stderr)
                return 1
        return 0

    summary = run_profile_eval(args.profile, settings)
    print(json.dumps(summary.model_dump(exclude={"cases"}), indent=2))
    if args.gate:
        errs = check_ci_gate(summary)
        if errs:
            print("CI EVAL GATE FAILED:", "; ".join(errs), file=sys.stderr)
            return 1
        print(f"CI EVAL GATE PASSED ({args.profile})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
