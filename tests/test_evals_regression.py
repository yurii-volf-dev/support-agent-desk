"""Regression tests proving v2_tuned beats v1_baseline and passes CI quality gates."""

from pathlib import Path

from support_desk.config import Settings
from support_desk.evals.runner import build_comparison_report, check_ci_gate


def test_v2_tuned_improves_over_v1_baseline_and_passes_gate() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    settings = Settings(
        provider_mode="replay",
        kb_dir=str(repo_root / "docs" / "kb"),
        golden_set_path=str(repo_root / "evals" / "golden_set.jsonl"),
        human_audit_path=str(repo_root / "evals" / "human_audit_20.jsonl"),
    )
    report = build_comparison_report(settings, command="pytest")

    assert report.tuned.total_tickets == 64
    assert report.tuned.human_audit.total_cases == 20
    assert report.tuned.action_accuracy > report.baseline.action_accuracy
    assert report.tuned.escalation_recall >= report.baseline.escalation_recall
    assert report.tuned.critical_under_escalations == 0
    assert report.tuned.auto_resolved_without_citation == 0
    assert report.tuned.citation_validity_rate == 1.0
    assert check_ci_gate(report.tuned) == []
