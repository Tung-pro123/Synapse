"""Apply the irony evaluation criteria after the existing ABSA promotion gate."""
import math


def compare(baseline, candidate, *, legacy_passed, operating_limits_passed):
    failures = []
    if not baseline.get("input_sha256") or baseline["input_sha256"] != candidate.get("input_sha256"):
        failures.append("different_evaluation_data")
    if any(report.get("source") != "independent_human_reviewed" for report in (baseline, candidate)):
        failures.append("independent_review_required")
    if baseline.get("method") != candidate.get("method"):
        failures.append("different_evaluation_methods")
    if baseline.get("checkpoint_sha256") and baseline["checkpoint_sha256"] == candidate.get("checkpoint_sha256"):
        failures.append("same_checkpoint")
    if not legacy_passed:
        failures.append("legacy_gate_required")
    if not operating_limits_passed:
        failures.append("operating_limits_required")
    try:
        old, new = (report["runtime"] for report in (baseline, candidate))
        for metrics in (old, new):
            if type(metrics["negative_rows"]) is not int or metrics["negative_rows"] <= 0:
                raise ValueError("Missing negative examples")
            for key in ("coverage", "false_praise_rate"):
                value = metrics[key]
                if type(value) not in (float, int) or not math.isfinite(value) or not 0 <= value <= 1:
                    raise ValueError(f"Invalid {key}")
        if old["negative_rows"] != new["negative_rows"]:
            failures.append("different_negative_counts")
        if new["coverage"] <= 0 or new["coverage"] < old["coverage"]:
            failures.append("coverage_regression")
        if new["false_praise_rate"] >= old["false_praise_rate"]:
            failures.append("false_praise_not_improved")
    except (KeyError, ValueError, TypeError):
        failures.append("invalid_or_missing_metrics")
    return {"eligible": not failures, "failures": failures}


def main():
    import argparse
    import json
    from pathlib import Path

    from scripts.audit_irony_dataset import write_json
    from services.streaming.sentiment_retrain import evaluate_promotion_gate

    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("baseline", "candidate", "output"):
        parser.add_argument(f"--{field}", required=True, type=Path)
    parser.add_argument("--legacy-bundle", type=Path)
    parser.add_argument("--operating-limits-passed", action="store_true")
    args = parser.parse_args()
    baseline, candidate = [json.loads(path.read_text(encoding="utf8")) for path in (args.baseline, args.candidate)]
    legacy = None
    if args.legacy_bundle:
        bundle = json.loads(args.legacy_bundle.read_text(encoding="utf8"))
        legacy = evaluate_promotion_gate(bundle["baseline"], bundle["candidate"],
                                         prev_regression=bundle["baseline_regression"],
                                         new_regression=bundle["candidate_regression"])
    decision = compare(baseline, candidate, legacy_passed=bool(legacy and legacy.get("passed") is True),
                       operating_limits_passed=args.operating_limits_passed)
    decision["legacy"] = legacy
    args.output.mkdir(parents=True, exist_ok=True)
    write_json(args.output / "decision.json", decision)
    findings = "\n".join(f"- {reason}" for reason in decision["failures"])
    (args.output / "comparison.md").write_text(
        f"# Kết quả đối chiếu\n\nĐủ điều kiện đề xuất phát hành: {decision['eligible']}\n\n{findings}\n",
        encoding="utf8",
    )


if __name__ == "__main__":
    main()
