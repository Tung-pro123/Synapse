"""Automated evaluation runner with independent testsets, real BM25 baseline, and P@10/R@10/F1 metrics (Module 03)."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
from uuid import uuid4

from services.ai_engine import LumaResponseEngine
from services.ai_engine.kb import bm25_rank_cached
from services.ai_engine.llm_client import RotatingLLMClient

EVAL_DIR = Path(__file__).resolve().parents[2] / "data" / "eval"
_ENGINE_CACHE: dict[str, LumaResponseEngine] = {}


def normalize_source_id(source: str) -> str:
    """Strip kb://lumaplay/ URI prefix and surrounding whitespace."""
    return str(source or "").strip().replace("kb://lumaplay/", "")


def _normalize_question_time(raw_time: str) -> str:
    cleaned = str(raw_time or "").strip()
    if not cleaned:
        return datetime.now(timezone(offset=datetime.now().astimezone().utcoffset() or datetime.timezone.utc)).isoformat()
    if len(cleaned) == 16 and " " in cleaned:
        return f"{cleaned.replace(' ', 'T')}:00+07:00"
    if len(cleaned) == 19 and " " in cleaned:
        return f"{cleaned.replace(' ', 'T')}+07:00"
    return cleaned


def list_testsets() -> list[dict[str, Any]]:
    """List available independent JSON testsets in data/eval/."""
    if not EVAL_DIR.exists():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(EVAL_DIR.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        cases = payload.get("cases") if isinstance(payload, dict) else []
        if not isinstance(cases, list):
            cases = []
        name = str(payload.get("name") or path.stem.replace("testset_", ""))
        items.append({
            "name": name,
            "file": path.name,
            "description": str(payload.get("description") or ""),
            "source": str(payload.get("source") or ""),
            "count": len(cases),
        })
    return items


def _find_testset_path(name: str) -> Path:
    clean = str(name or "core_v1").strip()
    candidates = [
        EVAL_DIR / f"testset_{clean}.json",
        EVAL_DIR / f"{clean}.json",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    if EVAL_DIR.exists():
        for path in sorted(EVAL_DIR.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("name") == clean:
                    return path
            except (OSError, json.JSONDecodeError):
                continue
    raise FileNotFoundError(f"Testset '{name}' not found in {EVAL_DIR}")


def load_testset(name: str = "core_v1") -> list[dict[str, Any]]:
    """Load test cases from an independent JSON testset in data/eval/."""
    path = _find_testset_path(name)
    payload = json.loads(path.read_text(encoding="utf-8"))
    cases = payload.get("cases") if isinstance(payload, dict) else payload
    if not isinstance(cases, list):
        raise ValueError(f"Invalid testset structure in {path}")
    return [dict(c) for c in cases]


def retrieval_metrics(retrieved: list[str], relevant: list[str], k: int = 10) -> dict[str, float]:
    """Compute Precision@k, Recall@k, and F1 over retrieved ranked source IDs.

    Precision@k is computed over the number of documents actually returned (<= k),
    i.e. |top_k ∩ relevant| / len(top_k) (0.0 when top_k is empty).
    Recall@k is |top_k ∩ relevant| / |relevant| (0.0 when relevant is empty).
    """
    dedup_top: list[str] = []
    seen: set[str] = set()
    for item in retrieved:
        norm = normalize_source_id(item)
        if norm and norm not in seen:
            seen.add(norm)
            dedup_top.append(norm)
        if len(dedup_top) >= k:
            break

    rel_set = {normalize_source_id(r) for r in relevant if normalize_source_id(r)}
    if not rel_set:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0}

    hits = len(set(dedup_top).intersection(rel_set))
    precision = hits / len(dedup_top) if dedup_top else 0.0
    recall = hits / len(rel_set)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def build_engine(engine_config: str = "deterministic", reset_kb: bool = False) -> LumaResponseEngine:
    """Return a cached LumaResponseEngine configured for deterministic, ollama, or gemini mode."""
    cfg = str(engine_config or "deterministic").strip().lower()
    if cfg not in {"deterministic", "ollama", "gemini"}:
        raise ValueError(f"Unsupported engine_config: {engine_config}")
    if reset_kb or cfg not in _ENGINE_CACHE:
        if cfg == "deterministic":
            llm = RotatingLLMClient(provider="none", api_keys=[])
        elif cfg == "ollama":
            llm = RotatingLLMClient(
                provider="ollama",
                model=os.getenv("SYNAPSE_EVAL_OLLAMA_MODEL", "qwen3:8b"),
            )
        else:
            llm = RotatingLLMClient(provider="gemini")
        _ENGINE_CACHE[cfg] = LumaResponseEngine(llm_client=llm)
    return _ENGINE_CACHE[cfg]


def _extract_expected_sources(case: dict[str, Any]) -> list[str]:
    raw_ids = case.get("expected_source_ids") or []
    ids = [normalize_source_id(s) for s in raw_ids if normalize_source_id(s)]
    if not ids:
        prefix = normalize_source_id(case.get("expected_source_prefix") or "")
        if prefix:
            ids = [prefix]
    return ids


def run_case_system(engine: LumaResponseEngine, case: dict[str, Any]) -> dict[str, Any]:
    """Execute one evaluation case against LumaResponseEngine and evaluate explicit assertions."""
    t0 = time.perf_counter()
    iso_time = _normalize_question_time(str(case.get("question_time") or "2026-09-28 16:15:32"))
    eval_msg_id = f"EVAL_{case.get('test_id', 'CASE')}_{uuid4().hex[:6]}"
    film_raw = str(case.get("film_id") or "").strip().upper()
    payload: dict[str, Any] = {
        "message_id": eval_msg_id,
        "conversation_id": f"CONV_{eval_msg_id}",
        "film_id": film_raw or None,
        "pipeline_stage": "ANALYZED_ONLY",
        "content": str(case.get("question") or ""),
        "created_at": iso_time,
    }
    if case.get("conversation_history"):
        payload["conversation_history"] = case["conversation_history"]

    res = engine.process_envelope(
        {
            "type": "event",
            "run_id": f"eval_suite_{eval_msg_id}",
            "event_id": f"EVT_{eval_msg_id}",
            "business_event_id": eval_msg_id,
            "event_time": iso_time,
            "payload": payload,
        }
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

    actual_action = str(res.get("action") or "escalate")
    cited_raw = list(res.get("rag_sources") or res.get("citations") or [])
    cited_sources = [normalize_source_id(s) for s in cited_raw if normalize_source_id(s)]
    valid_sources = (res.get("trace") or {}).get("retrieval", {}).get("valid_sources", [])
    retrieved_top10 = [
        normalize_source_id(s["source_id"]) for s in valid_sources[:10] if s.get("source_id")
    ]
    if not retrieved_top10 and cited_sources:
        retrieved_top10 = list(cited_sources[:10])

    actual_answer = str(res.get("reply_text") or res.get("answer") or "")
    resolved_ctx = (res.get("trace") or {}).get("resolved_context", {})
    resolved_film_id = str(resolved_ctx.get("film_id") or "")
    resolved_film_title = str(resolved_ctx.get("film_title") or "")

    expected_action = str(case.get("expected_action") or "reply")
    expected_sources = _extract_expected_sources(case)
    expected_prefix = str(case.get("expected_source_prefix") or "")
    expected_keywords = [str(k) for k in (case.get("expected_keywords") or [])]

    assertions: list[dict[str, Any]] = []
    action_ok = actual_action == expected_action
    assertions.append({
        "name": "action",
        "expected": expected_action,
        "actual": actual_action,
        "passed": action_ok,
    })

    if expected_sources or expected_prefix:
        pool = set(cited_sources) | set(retrieved_top10)
        if expected_sources:
            src_ok = any(exp in pool for exp in expected_sources)
            exp_label = ", ".join(expected_sources)
        else:
            norm_pref = normalize_source_id(expected_prefix)
            src_ok = any(s.startswith(norm_pref) for s in pool)
            exp_label = expected_prefix
        assertions.append({
            "name": "source",
            "expected": exp_label,
            "actual": ", ".join(cited_sources or retrieved_top10) or "none",
            "passed": src_ok,
        })

    if expected_keywords and expected_action == "reply":
        searchable = f"{actual_answer} {resolved_film_id} {resolved_film_title}".lower()
        missing_kw = [kw for kw in expected_keywords if kw.lower() not in searchable]
        assertions.append({
            "name": "keywords",
            "expected": ", ".join(expected_keywords),
            "actual": "matched" if not missing_kw else f"missing: {', '.join(missing_kw)}",
            "passed": len(missing_kw) == 0,
        })

    guardrail_ok = bool(res.get("guardrail_passed", True))
    assertions.append({
        "name": "guardrail",
        "expected": "True",
        "actual": str(guardrail_ok),
        "passed": guardrail_ok,
    })

    passed = all(a["passed"] for a in assertions)
    rm = retrieval_metrics(retrieved_top10, expected_sources, k=10) if expected_sources else None

    return {
        "test_id": str(case.get("test_id") or ""),
        "category": str(case.get("category") or "general"),
        "question": str(case.get("question") or ""),
        "film_id": film_raw,
        "question_time": str(case.get("question_time") or ""),
        "expected_action": expected_action,
        "actual_action": actual_action,
        "expected_sources": expected_sources,
        "retrieved_top10": retrieved_top10,
        "cited_sources": cited_sources,
        "sources": [f"kb://lumaplay/{s}" if not s.startswith("kb://") else s for s in cited_sources],
        "answer": actual_answer,
        "assertions": assertions,
        "status": "PASS" if passed else "FAIL",
        "latency_ms": elapsed_ms,
        "p_at_10": rm["precision"] if rm else None,
        "r_at_10": rm["recall"] if rm else None,
        "expected": f"{expected_action} ({expected_prefix or ', '.join(expected_sources) or 'no source'})",
        "actual": (
            f"{actual_action}: "
            f"{(actual_answer[:90] + '...') if len(actual_answer) > 90 else (actual_answer or res.get('escalation_reason') or '')}"
        ),
    }


def run_case_baseline(kb: Any, case: dict[str, Any]) -> dict[str, Any]:
    """Run a naive BM25 keyword baseline (no temporal filtering, no M3 history, no M4 verifier)."""
    t0 = time.perf_counter()
    rows, doc_tokens, doc_lengths, df, avg_len = kb.get_general_and_qa_index()
    ranked = bm25_rank_cached(
        str(case.get("question") or ""),
        rows,
        doc_tokens,
        doc_lengths,
        df,
        avg_len,
        intent="general_question",
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

    top10 = [normalize_source_id(r["source_id"]) for _, r in ranked[:10] if r.get("source_id")]
    baseline_action = "reply" if ranked and ranked[0][0] > 0 else "escalate"
    expected_action = str(case.get("expected_action") or "reply")
    expected_sources = _extract_expected_sources(case)

    action_ok = baseline_action == expected_action
    source_ok = True if not expected_sources else (bool(top10) and top10[0] in expected_sources)
    passed = action_ok and source_ok

    rm = retrieval_metrics(top10, expected_sources, k=10) if expected_sources else None
    return {
        "test_id": str(case.get("test_id") or ""),
        "expected_action": expected_action,
        "actual_action": baseline_action,
        "top10": top10,
        "status": "PASS" if passed else "FAIL",
        "latency_ms": elapsed_ms,
        "p_at_10": rm["precision"] if rm else None,
        "r_at_10": rm["recall"] if rm else None,
    }


def _aggregate_block(case_rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = max(len(case_rows), 1)
    passed = sum(1 for r in case_rows if r["status"] == "PASS")
    failed = len(case_rows) - passed
    action_hits = sum(1 for r in case_rows if r["actual_action"] == r["expected_action"])

    ret_rows = [r for r in case_rows if r.get("p_at_10") is not None]
    if ret_rows:
        avg_p = sum(float(r["p_at_10"]) for r in ret_rows) / len(ret_rows)
        avg_r = sum(float(r["r_at_10"]) for r in ret_rows) / len(ret_rows)
    else:
        avg_p = 0.0
        avg_r = 0.0
    f1 = (2 * avg_p * avg_r / (avg_p + avg_r)) if (avg_p + avg_r) > 0 else 0.0

    latencies = sorted(float(r["latency_ms"]) for r in case_rows)
    avg_lat = sum(latencies) / total if latencies else 0.0
    p95_lat = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0.0

    return {
        "total": len(case_rows),
        "passed": passed,
        "failed": failed,
        "pass_rate": round((passed / total) * 100, 1),
        "action_accuracy": round((action_hits / total) * 100, 1),
        "precision_at_10": round(avg_p, 3),
        "recall_at_10": round(avg_r, 3),
        "f1_score": round(f1, 3),
        "avg_latency_ms": round(avg_lat, 1),
        "p95_latency_ms": round(p95_lat, 1),
    }


def run_evaluation(
    cases: list[dict[str, Any]],
    engine_config: str = "deterministic",
    include_baseline: bool = True,
    testset_name: str = "custom",
    reset_kb: bool = False,
) -> dict[str, Any]:
    """Run an automated evaluation suite on LumaResponseEngine and a real BM25 baseline."""
    engine = build_engine(engine_config, reset_kb=reset_kb)
    engine.reset_session()

    sys_results: list[dict[str, Any]] = []
    base_results: list[dict[str, Any]] = []

    for case in cases:
        sys_row = run_case_system(engine, case)
        if include_baseline:
            base_row = run_case_baseline(engine.kb, case)
            sys_row["baseline_status"] = base_row["status"]
            sys_row["baseline_top10"] = base_row["top10"]
            sys_row["baseline_action"] = base_row["actual_action"]
            base_results.append(base_row)
        else:
            sys_row["baseline_status"] = None
            sys_row["baseline_top10"] = []
        sys_results.append(sys_row)

    system_block = _aggregate_block(sys_results)
    baseline_block = _aggregate_block(base_results) if include_baseline else None

    return {
        "testset": testset_name,
        "engine_config": engine_config,
        "run_at": datetime.now(timezone.utc).isoformat(),
        "system": system_block,
        "baseline": baseline_block,
        # Top-level summary fields preserved for backward compatibility
        "total": system_block["total"],
        "passed": system_block["passed"],
        "failed": system_block["failed"],
        "pass_rate": system_block["pass_rate"],
        "precision_at_10": system_block["precision_at_10"],
        "recall_at_10": system_block["recall_at_10"],
        "f1_score": system_block["f1_score"],
        "avg_latency_ms": system_block["avg_latency_ms"],
        "p95_latency_ms": system_block["p95_latency_ms"],
        "baseline_pass_rate": baseline_block["pass_rate"] if baseline_block else 0.0,
        "results": sys_results,
    }


def format_markdown_report(runs: list[dict[str, Any]]) -> str:
    """Render evaluation run summaries and per-case results as Markdown."""
    lines = [
        "# Kết Quả Chạy Đánh Giá Tự Động — Synapse Track 2",
        "",
        f"Thời điểm chạy: `{datetime.now(timezone.utc).isoformat()}`",
        "",
    ]
    for run in runs:
        sys_m = run["system"]
        base_m = run.get("baseline") or {}
        lines.extend([
            f"## Tập test: `{run['testset']}` · Cấu hình: `{run['engine_config']}`",
            "",
            "| Hệ thống | Pass / Total | Pass Rate | Action Acc | Precision@10 | Recall@10 | F1 | Avg Latency | P95 Latency |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            f"| **Synapse M1-M4** | {sys_m['passed']}/{sys_m['total']} | {sys_m['pass_rate']}% | {sys_m['action_accuracy']}% | {sys_m['precision_at_10']:.3f} | {sys_m['recall_at_10']:.3f} | {sys_m['f1_score']:.3f} | {sys_m['avg_latency_ms']} ms | {sys_m['p95_latency_ms']} ms |",
        ])
        if base_m:
            lines.append(
                f"| **Baseline (BM25 thuần)** | {base_m['passed']}/{base_m['total']} | {base_m['pass_rate']}% | {base_m['action_accuracy']}% | {base_m['precision_at_10']:.3f} | {base_m['recall_at_10']:.3f} | {base_m['f1_score']:.3f} | {base_m['avg_latency_ms']} ms | {base_m['p95_latency_ms']} ms |"
            )
        lines.extend([
            "",
            "| Mã | Nhóm | Câu hỏi | Kỳ vọng | Thực tế | Nguồn trích | P@10 | R@10 | System | Baseline | Latency |",
            "|---|---|---|---|---|---|---:|---:|---|---|---:|",
        ])
        for r in run["results"]:
            p_str = f"{r['p_at_10']:.2f}" if r["p_at_10"] is not None else "—"
            r_str = f"{r['r_at_10']:.2f}" if r["r_at_10"] is not None else "—"
            srcs = ", ".join(r["cited_sources"]) or "—"
            lines.append(
                f"| `{r['test_id']}` | `{r['category']}` | {r['question']} | `{r['expected_action']}` | `{r['actual_action']}` | `{srcs}` | {p_str} | {r_str} | **{r['status']}** | {r.get('baseline_status') or '—'} | {r['latency_ms']} ms |"
            )
        lines.append("")
    return "\n".join(lines)


def _print_cli_summary(runs: list[dict[str, Any]]) -> None:
    for run in runs:
        sys_m = run["system"]
        base_m = run.get("baseline") or {}
        print(f"\n=== Testset: {run['testset']} | Engine: {run['engine_config']} ===")
        print(
            f"System  : {sys_m['passed']}/{sys_m['total']} PASS ({sys_m['pass_rate']}%) | "
            f"P@10={sys_m['precision_at_10']:.3f} R@10={sys_m['recall_at_10']:.3f} F1={sys_m['f1_score']:.3f} | "
            f"avg={sys_m['avg_latency_ms']}ms p95={sys_m['p95_latency_ms']}ms"
        )
        if base_m:
            print(
                f"Baseline: {base_m['passed']}/{base_m['total']} PASS ({base_m['pass_rate']}%) | "
                f"P@10={base_m['precision_at_10']:.3f} R@10={base_m['recall_at_10']:.3f} F1={base_m['f1_score']:.3f} | "
                f"avg={base_m['avg_latency_ms']}ms"
            )
        print(f"{'ID':<6} {'Category':<24} {'Expected':<10} {'Actual':<10} {'System':<7} {'Base':<6} {'Cited':<18} {'ms':>6}")
        print("-" * 92)
        for r in run["results"]:
            cited = ",".join(r["cited_sources"]) or "-"
            print(
                f"{r['test_id']:<6} {r['category']:<24} {r['expected_action']:<10} {r['actual_action']:<10} "
                f"{r['status']:<7} {str(r.get('baseline_status') or '-'):<6} {cited:<18} {r['latency_ms']:>6.1f}"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Synapse Module 03 automated evaluation.")
    parser.add_argument(
        "--testset",
        action="append",
        dest="testsets",
        help="Testset name in data/eval/ (repeatable, defaults to core_v1).",
    )
    parser.add_argument(
        "--engine",
        default="deterministic",
        choices=["deterministic", "ollama", "gemini"],
        help="AI engine configuration to evaluate.",
    )
    parser.add_argument("--report", default="", help="Optional path to write Markdown evaluation report.")
    parser.add_argument(
        "--min-pass-rate",
        type=float,
        default=0.8,
        help="Minimum required pass rate (0..1 fraction or 0..100 percentage) for exit code 0.",
    )
    args = parser.parse_args(argv)

    testsets = args.testsets or ["core_v1"]
    runs: list[dict[str, Any]] = []
    for name in testsets:
        cases = load_testset(name)
        runs.append(run_evaluation(cases, engine_config=args.engine, include_baseline=True, testset_name=name))

    _print_cli_summary(runs)

    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(format_markdown_report(runs), encoding="utf-8")
        print(f"\nWrote markdown report to {report_path}")

    min_pct = args.min_pass_rate * 100.0 if args.min_pass_rate <= 1.0 else float(args.min_pass_rate)
    total_cases = sum(r["total"] for r in runs)
    total_passed = sum(r["passed"] for r in runs)
    overall_pct = (total_passed / max(total_cases, 1)) * 100.0
    if overall_pct < min_pct:
        print(f"\nFAILED threshold: overall pass rate {overall_pct:.1f}% < {min_pct:.1f}%", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
