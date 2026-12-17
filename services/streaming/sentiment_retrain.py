"""Offline batch Active Learning & Distillation orchestrator for ViSoBERT + RouteLLM retraining.

Strictly separates online inference (SQLite logging only) from scheduled offline batch retraining:
1. Single-instance lock prevents concurrent cron overlaps.
2. Fast read-only SQLite check (<50ms, 0 GPU) exits early unless unconsumed Gold/Silver batch threshold is met.
3. Frozen-Eval Incremental Split preserves test.jsonl byte-for-byte with zero cross-split leakage.
4. Weighted ViSoBERT + RouteLLM training respects CPU thread caps, VRAM guard & Gemini RPM budget.
5. 4-gate Promotion Gate prevents any regression before atomic manifest swap, chunked watermark update & warm reload.
"""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
import re
from pathlib import Path
import sqlite3
from typing import Any, Callable, Iterator
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from services.ai_engine.llm_client import load_local_env
from services.sync_and_eval.absa_schema import absa_migration_statements

from .data_io import read_rows, write_rows
from .real_comments import (
    export_active_learning_from_db,
    export_router_feedback_pairs_from_db,
)
from .sentiment_absa import ASPECTS, POLARITIES
from .sentiment_split import SPLIT_NAMES, build_incremental_splits, verify_split_integrity


DEFAULT_DB_PATH = Path("tmp/react-dashboard.sqlite3")
DEFAULT_BASE_SPLITS = Path("tmp/sentiment-pilot/splits-v2")
DEFAULT_CONTRASTS = Path("data/eval/sentiment_contrasts.csv")
DEFAULT_MODELS_ROOT = Path("tmp/sentiment-models")
DEFAULT_PREV_MODEL_DIR = Path("tmp/sentiment-models/visobert-absa-v2")
DEFAULT_MANIFEST_PATH = Path("tmp/sentiment-models/active_manifest.json")
DEFAULT_TEACHER_CACHE = Path("tmp/sentiment-pilot/teacher-gemini-cache.jsonl")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pid_alive(pid: int) -> bool:
    """Safely check whether a process ID is alive on both Windows (Win32 API) and POSIX."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            # Error 5 (ACCESS_DENIED) means process exists under another privilege level
            return ctypes.get_last_error() == 5 or kernel32.GetLastError() == 5
        try:
            exit_code = ctypes.c_ulong(0)
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


@contextmanager
def _single_instance_lock(lock_path: Path) -> Iterator[bool]:
    """Serialize retraining with an OS lock whose ownership ends if the process exits."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    mutex_path = lock_path.with_suffix(".mutex")
    # Keep the inode in place so every contender continues locking the same file.
    with mutex_path.open("a+b") as mutex:
        try:
            if os.name == "nt":
                import msvcrt
                mutex.seek(0)
                msvcrt.locking(mutex.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(mutex.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
            return
        except OSError as exc:
            if os.name != "nt" or exc.errno not in (11, 13, 36):
                raise
            yield False
            return

        # Respect a runner still using the earlier PID lock convention.
        if lock_path.is_file():
            try:
                old_pid = int(json.loads(lock_path.read_text(encoding="utf-8")).get("pid") or 0)
            except (ValueError, TypeError, OSError, AttributeError):
                old_pid = 0
            if _pid_alive(old_pid):
                yield False
                return
        _atomic_write_json(lock_path, {"pid": os.getpid(), "acquired_at": _utc_now_iso()})
        try:
            yield True
        finally:
            lock_path.unlink(missing_ok=True)


def _ensure_retrain_tables_sync(db_path: Path) -> None:
    """Ensure the retrain log and migrate the existing ABSA table for cron runs."""
    with closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS absa_retrain_runs (
                run_id TEXT PRIMARY KEY,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                status TEXT NOT NULL CHECK(status IN ('running', 'skipped', 'rejected', 'promoted', 'failed')),
                unconsumed_gold_count INTEGER NOT NULL DEFAULT 0,
                unconsumed_silver_count INTEGER NOT NULL DEFAULT 0,
                candidate_model_dir TEXT,
                candidate_router_path TEXT,
                metrics_json TEXT NOT NULL DEFAULT '{}',
                reason TEXT NOT NULL DEFAULT ''
            )
            """
        )
        cols = {r[1] for r in conn.execute("PRAGMA table_info(comment_sentiment_analyses)").fetchall()}
        for sql in absa_migration_statements(cols):
            conn.execute(sql)
        conn.commit()


def count_unconsumed_active_samples(db_path: Path, *, min_silver_chars: int = 6) -> dict[str, int]:
    """Count unconsumed Gold & Silver samples in read-only mode (<50ms, zero PyTorch/GPU overhead)."""
    if not db_path.exists():
        return {"gold": 0, "silver": 0, "total": 0}
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5.0)) as conn:
        conn.row_factory = sqlite3.Row
        cols = {r[1] for r in conn.execute("PRAGMA table_info(comment_sentiment_analyses)").fetchall()}
        msg_cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)").fetchall()}
        if not cols or not msg_cols:
            return {"gold": 0, "silver": 0, "total": 0}
        hv_expr = "COALESCE(s.human_verified, 0)" if "human_verified" in cols else "0"
        consumed_filter = "AND s.consumed_by_run_id IS NULL" if "consumed_by_run_id" in cols else ""
        mod_filter = (
            "AND COALESCE(m.moderation_status, 'visible') != 'removed'"
            if "moderation_status" in msg_cols
            else ""
        )
        ver_filter = (
            "AND COALESCE(s.content_version, 1) = COALESCE(m.content_version, 1)"
            if ("content_version" in cols and "content_version" in msg_cols)
            else ""
        )
        rows = conn.execute(
            f"""
            SELECT {hv_expr} AS human_verified, s.routing, s.parent_text, m.raw_text
            FROM comment_sentiment_analyses s
            JOIN messages m ON m.message_id = s.message_id
            WHERE s.source NOT IN ('film_support', 'human_support_reply')
              AND s.status IN ('labeled', 'uncertain')
              AND m.raw_text != ''
              {consumed_filter}
              {mod_filter}
              {ver_filter}
            """
        ).fetchall()
    gold = 0
    silver = 0
    for r in rows:
        if bool(r["human_verified"]):
            gold += 1
        elif str(r["routing"] or "") in {"escalated_selective", "escalated_routellm"}:
            txt = str(r["raw_text"] or "").strip()
            ptxt = str(r["parent_text"] or "").strip()
            if len(txt) >= min_silver_chars or ptxt:
                silver += 1
    return {"gold": gold, "silver": silver, "total": gold + silver}


def _record_retrain_run(
    db_path: Path,
    *,
    run_id: str,
    started_at: str,
    finished_at: str | None,
    status: str,
    unconsumed_gold: int,
    unconsumed_silver: int,
    candidate_model_dir: str | None = None,
    candidate_router_path: str | None = None,
    metrics: dict[str, Any] | None = None,
    reason: str = "",
) -> None:
    _ensure_retrain_tables_sync(db_path)
    with closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute(
            """
            INSERT INTO absa_retrain_runs (
                run_id, started_at, finished_at, status,
                unconsumed_gold_count, unconsumed_silver_count,
                candidate_model_dir, candidate_router_path, metrics_json, reason
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                finished_at = excluded.finished_at,
                status = excluded.status,
                candidate_model_dir = COALESCE(excluded.candidate_model_dir, absa_retrain_runs.candidate_model_dir),
                candidate_router_path = COALESCE(excluded.candidate_router_path, absa_retrain_runs.candidate_router_path),
                metrics_json = excluded.metrics_json,
                reason = excluded.reason
            """,
            (
                run_id,
                started_at,
                finished_at,
                status,
                int(unconsumed_gold),
                int(unconsumed_silver),
                candidate_model_dir,
                candidate_router_path,
                json.dumps(metrics or {}, ensure_ascii=False),
                reason,
            ),
        )
        conn.commit()


def _mark_consumed_watermark_chunked(
    db_path: Path,
    samples: list[dict[str, Any]],
    run_id: str,
) -> int:
    """Mark only the exact, still-current label revisions used by the candidate."""
    with closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn, conn:
        cur = conn.executemany(
            """
            UPDATE comment_sentiment_analyses
            SET consumed_by_run_id = ?
            WHERE message_id = ? AND content_version = ? AND updated_at = ?
              AND consumed_by_run_id IS NULL
              AND EXISTS (
                  SELECT 1 FROM messages m
                  WHERE m.message_id = comment_sentiment_analyses.message_id
                    AND m.content_version = comment_sentiment_analyses.content_version
                    AND m.moderation_status != 'removed'
              )
            """,
            [(run_id, row["upstream_message_id"], row["content_version"], row["label_updated_at"]) for row in samples],
        )
        return cur.rowcount


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp_path), str(path))


def _resolve_active_model_dir(manifest_path: Path, fallback_prev_dir: Path) -> Path:
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("model_dir"):
                cand = Path(str(data["model_dir"]))
                if cand.exists():
                    return cand
        except Exception:
            pass
    return fallback_prev_dir


def _unit_metric(value: Any) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Expected a finite metric between 0 and 1")
    return float(value)


def _positive_count(value: Any) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError("Expected a positive sample count")
    return value


def _check_hash(value: Any) -> None:
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("Missing or invalid evaluation fingerprint")


def _extract_gate_metrics(report: dict[str, Any]) -> dict[str, float]:
    meta = report["evaluation"]
    if meta["method"] != "absa-v1":
        raise ValueError("Unsupported evaluation method")
    for name in ("test_sha256", "contrast_sha256"):
        _check_hash(meta[name])
    _positive_count(meta["test_count"])
    test = report["test"]
    contrasts = report["contrast_sets"]
    groups = _positive_count(contrasts["groups"])
    correct = contrasts["groups_correct"]
    if type(correct) is not int or not 0 <= correct <= groups:
        raise ValueError("Invalid contrast group count")
    return {
        "film6_macro_f1": _unit_metric(test["film6_mean_polarity_macro_f1"]),
        "synapse_praise_f1": _unit_metric(test["synapse_any_film_praise"]["f1"]),
        "playback_neg_f1": _unit_metric(test["aspects"]["playback"]["classes"]["negative"]["f1"]),
        "contrast_groups_correct": correct,
    }


def _fingerprint(rows: list[dict[str, Any]]) -> str:
    return sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def evaluate_checkpoint(model_dir: Path, test_path: Path, contrast_path: Path) -> dict[str, Any]:
    """Re-score either checkpoint on the same frozen inputs and inference settings."""
    from .sentiment_absa import evaluate_contrast_file, predict_records, score_predictions
    from .sentiment_runtime import _build_bundle_from_disk

    test_rows = read_rows(test_path)
    bundle = _build_bundle_from_disk(model_dir, model_dir / "unused-router.json", "auto")
    model, tokenizer = bundle["model"], bundle["tokenizer"]
    options = {key: bundle[key] for key in ("device", "logit_bias", "temperature")}
    predictions, _ = predict_records(model, tokenizer, test_rows, **options)
    return {
        "test": score_predictions(test_rows, predictions),
        "contrast_sets": evaluate_contrast_file(model, tokenizer, contrast_path, **options),
        "evaluation": {
            "method": "absa-v1",
            "test_sha256": _fingerprint(test_rows),
            "contrast_sha256": _fingerprint(read_rows(contrast_path)),
            "test_count": len(test_rows),
        },
    }


def evaluate_escalated_regression_set(
    model_dir: Path,
    regression_rows: list[dict[str, Any]],
    *,
    tau: float = 0.72,
) -> dict[str, Any]:
    """Score local-only ViSoBERT on human-verified rows that previously required Gemini escalation."""
    if not regression_rows:
        return {"n_regression": 0, "exact_match_rate": 1.0, "escalation_rate": 0.0}
    from .sentiment_absa import _predictions_from_raw_logits, collect_raw_logits
    from .sentiment_router import _load_visobert_checkpoint, should_route_to_teacher

    model, tok, ckpt, dev = _load_visobert_checkpoint(model_dir)
    raw_a, raw_i, raw_u, _ = collect_raw_logits(model, tok, regression_rows, device=dev)
    preds = _predictions_from_raw_logits(
        regression_rows,
        raw_a,
        raw_i,
        raw_u,
        logit_bias=ckpt.get("logit_bias"),
        temperature=float(ckpt.get("temperature") or 1.0),
    )
    exact = 0
    would_escalate = 0
    for row, pred in zip(regression_rows, preds):
        if should_route_to_teacher(pred, mode="selective", threshold=tau):
            would_escalate += 1
        ann = row.get("annotation") or {}
        if ann.get("status") == "uncertain":
            if bool(pred.get("uncertain")):
                exact += 1
            continue
        gold_ops = {
            (op["aspect"], op["sentiment"])
            for op in (ann.get("opinions") or [])
            if op.get("aspect") in ASPECTS and op.get("sentiment") in POLARITIES
        }
        pred_ops = {
            (asp, pred["aspects"][asp]["label"])
            for asp in ASPECTS
            if pred["aspects"][asp]["label"] in POLARITIES
        }
        if not bool(pred.get("uncertain")) and pred_ops == gold_ops:
            exact += 1
    n = len(regression_rows)
    return {
        "n_regression": n,
        "exact_match_rate": round(exact / n, 4),
        "escalation_rate": round(would_escalate / n, 4),
    }


def evaluate_promotion_gate(
    prev_report: dict[str, Any] | None,
    new_report: dict[str, Any],
    *,
    prev_regression: dict[str, Any] | None = None,
    new_regression: dict[str, Any] | None = None,
    max_film6_drop: float = 0.005,
) -> dict[str, Any]:
    """Enforce 4 hard promotion gates before replacing the active model."""
    try:
        prev_m = _extract_gate_metrics(prev_report)
        new_m = _extract_gate_metrics(new_report)
        if prev_report["evaluation"] != new_report["evaluation"]:
            raise ValueError("Baseline and candidate evaluated on different inputs or methods")
        if prev_report["contrast_sets"]["groups"] != new_report["contrast_sets"]["groups"]:
            raise ValueError("Contrast group totals differ")
        if prev_regression is None or new_regression is None:
            raise ValueError("Independent Gold regression results required")
        for report in (prev_regression, new_regression):
            _positive_count(report["n_regression"])
            _check_hash(report["sha256"])
            _unit_metric(report["exact_match_rate"])
            _unit_metric(report["escalation_rate"])
            if not isinstance(report["method"], str) or not report["method"]:
                raise ValueError("Missing regression method")
        if any(prev_regression[key] != new_regression[key] for key in ("n_regression", "sha256", "method")):
            raise ValueError("Regression inputs or methods differ")
    except (TypeError, KeyError, ValueError) as exc:
        return {
            "passed": False,
            "gates": {"gate_evidence": False},
            "failures": [f"INVALID_EVALUATION_EVIDENCE: {exc}"],
            "delta": {},
        }
    g1 = new_m["film6_macro_f1"] >= (prev_m["film6_macro_f1"] - max_film6_drop)
    g2 = (
        new_m["synapse_praise_f1"] >= prev_m["synapse_praise_f1"]
        and new_m["playback_neg_f1"] >= prev_m["playback_neg_f1"]
    )
    g3 = new_m["contrast_groups_correct"] >= prev_m["contrast_groups_correct"]

    g4 = (
        new_regression["exact_match_rate"] >= prev_regression["exact_match_rate"]
        and new_regression["escalation_rate"] <= prev_regression["escalation_rate"]
    )

    failures: list[str] = []
    if not g1:
        failures.append(f"Gate1_film6({new_m['film6_macro_f1']:.4f} < {prev_m['film6_macro_f1'] - max_film6_drop:.4f})")
    if not g2:
        failures.append(
            f"Gate2_synapse_playback(praise {new_m['synapse_praise_f1']:.4f} vs {prev_m['synapse_praise_f1']:.4f}, "
            f"pb_neg {new_m['playback_neg_f1']:.4f} vs {prev_m['playback_neg_f1']:.4f})"
        )
    if not g3:
        failures.append(f"Gate3_contrasts({new_m['contrast_groups_correct']:.0f} < {prev_m['contrast_groups_correct']:.0f})")
    if not g4:
        failures.append(
            f"Gate4_regression(exact {new_regression['exact_match_rate']} vs {prev_regression['exact_match_rate']}, "
            f"esc {new_regression['escalation_rate']} vs {prev_regression['escalation_rate']})"
        )

    delta = {k: round(new_m[k] - prev_m[k], 4) for k in new_m}
    return {
        "passed": len(failures) == 0,
        "gates": {
            "gate1_film6": g1,
            "gate2_synapse_playback": g2,
            "gate3_contrasts": g3,
            "gate4_regression": g4,
        },
        "failures": failures,
        "new_metrics": new_m,
        "prev_metrics": prev_m,
        "prev_regression": prev_regression,
        "new_regression": new_regression,
        "delta": delta,
    }


def _notify_reload_endpoint(reload_url: str, *, run_id: str, reload_token: str | None = None, bearer_token: str | None = None) -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    token = (reload_token or os.getenv("SYNAPSE_RELOAD_TOKEN") or "").strip()
    if token:
        headers["X-Synapse-Reload-Token"] = token
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    req = Request(reload_url, data=json.dumps({"run_id": run_id}).encode("utf-8"), headers=headers, method="POST")
    try:
        with urlopen(req, timeout=30) as resp:
            return {"ok": True, "status_code": resp.status, "body": json.loads(resp.read().decode("utf-8") or "{}")}
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}


def _finish_prepared_candidate(
    *,
    db_path: Path,
    prepared: dict[str, Any],
    samples: list[dict[str, Any]],
    reload_url: str | None,
    reload_token: str | None,
    reload_bearer_token: str | None,
    reload_fn: Callable[[], dict[str, Any]] | None,
) -> dict[str, Any]:
    run_id = prepared["run_id"]
    if reload_fn is not None:
        reply = reload_fn()
    elif reload_url:
        reply = _notify_reload_endpoint(
            reload_url, run_id=run_id, reload_token=reload_token, bearer_token=reload_bearer_token
        )
    else:
        raise ValueError("Promotion requires a dashboard reload endpoint")

    ack = reply.get("body") if reply.get("ok") is True else reply
    if not isinstance(ack, dict) or ack.get("reloaded") is not True or any(
        ack.get(key) != prepared[key] for key in ("run_id", "model_dir", "router_path")
    ):
        return {"status": "pending_confirmation", "run_id": run_id, "reload": reply}

    _mark_consumed_watermark_chunked(db_path, samples, run_id)
    # Recover the full count if a previous attempt stopped after writing the watermark.
    with closing(sqlite3.connect(str(db_path))) as conn:
        marked = conn.execute(
            "SELECT COUNT(*) FROM comment_sentiment_analyses WHERE consumed_by_run_id = ?", (run_id,)
        ).fetchone()[0]
    _record_retrain_run(
        db_path, run_id=run_id, started_at=prepared["started_at"], finished_at=_utc_now_iso(),
        status="promoted", unconsumed_gold=sum(row["quality_tier"] == "gold" for row in samples),
        unconsumed_silver=sum(row["quality_tier"] != "gold" for row in samples),
        candidate_model_dir=prepared["model_dir"], candidate_router_path=prepared["router_path"],
        metrics={"gate": prepared["gate"], "marked_consumed": marked, "reload": ack},
        reason="PROMOTED_AND_CONFIRMED",
    )
    return {"status": "promoted", "run_id": run_id, "marked_consumed": marked, "reload": ack}


def run_retrain_pipeline(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    base_splits_dir: Path = DEFAULT_BASE_SPLITS,
    contrasts_path: Path = DEFAULT_CONTRASTS,
    gold_path: Path | None = None,
    models_root: Path = DEFAULT_MODELS_ROOT,
    prev_model_dir: Path | None = None,
    manifest_path: Path | None = None,
    teacher_cache_path: Path = DEFAULT_TEACHER_CACHE,
    teacher_provider: str = "gemini",
    teacher_model: str | None = None,
    teacher_sleep_ms: int = 1000,
    min_unconsumed_total: int = 200,
    min_unconsumed_gold: int = 50,
    force: bool = False,
    epochs: int = 4,
    batch_size: int = 32,
    lr: float = 3e-5,
    gpu_yield_ms: int = 15,
    init_from_prev: bool = False,
    irony_loss_weight: float = 0.0,
    out_version: str | None = None,
    reload_url: str | None = None,
    promote: bool = False,
    resume_run: str | None = None,
    reload_token: str | None = None,
    reload_bearer_token: str | None = None,
    seed: int = 42,
    # Dependency-injection hooks for deterministic offline testing
    train_fn: Callable[..., dict[str, Any]] | None = None,
    router_fn: Callable[..., dict[str, Any]] | None = None,
    regression_eval_fn: Callable[[Path, list[dict[str, Any]]], dict[str, Any]] | None = None,
    reload_fn: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute full offline batch Active Learning retrain cycle with lock, threshold, gate & hot-reload."""
    if irony_loss_weight and promote:
        raise ValueError("V3 irony candidates require independent evaluation before promotion")
    started_at = _utc_now_iso()
    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_id = resume_run or out_version or f"v3_{ts_tag}_{uuid4().hex[:10]}"
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", run_id):
        raise ValueError("Invalid run ID")
    resolved_manifest = manifest_path or (models_root / "active_manifest.json")
    lock_path = models_root / "retrain.lock"

    with _single_instance_lock(lock_path) as acquired:
        if not acquired:
            return {"status": "skipped", "run_id": run_id, "reason": "SKIPPED_ALREADY_RUNNING"}

        cand_root = (models_root / "candidates" / run_id).resolve()
        if resume_run:
            prepared = json.loads((cand_root / "prepared.json").read_text(encoding="utf-8"))
            split_manifest = json.loads((cand_root / "splits" / "manifest.json").read_text(encoding="utf-8"))
            new_samples = [row for row in split_manifest["accepted_active_records"] if not row["consumed_by_run_id"]]
            return _finish_prepared_candidate(
                db_path=db_path, prepared=prepared, samples=new_samples, reload_url=reload_url,
                reload_token=reload_token, reload_bearer_token=reload_bearer_token, reload_fn=reload_fn,
            )

        counts = count_unconsumed_active_samples(db_path)
        n_gold, n_silver, n_total = counts["gold"], counts["silver"], counts["total"]
        threshold_met = force or (n_gold >= int(min_unconsumed_gold)) or (n_total >= int(min_unconsumed_total))
        if not threshold_met:
            reason = (
                f"SKIPPED_BATCH_TOO_SMALL (gold={n_gold}/{min_unconsumed_gold}, "
                f"total={n_total}/{min_unconsumed_total})"
            )
            if db_path.exists():
                _record_retrain_run(
                    db_path,
                    run_id=run_id,
                    started_at=started_at,
                    finished_at=_utc_now_iso(),
                    status="skipped",
                    unconsumed_gold=n_gold,
                    unconsumed_silver=n_silver,
                    reason=reason,
                )
            return {
                "status": "skipped",
                "run_id": run_id,
                "reason": reason,
                "unconsumed": counts,
            }

        # Step 3: Read-only export from SQLite (<50ms) and close DB completely before training
        exclude_paths = tuple(p for p in (base_splits_dir / "test.jsonl", contrasts_path, gold_path) if p is not None)
        active_rows = export_active_learning_from_db(db_path, exclude_paths=exclude_paths)
        feedback_pairs = export_router_feedback_pairs_from_db(db_path, exclude_paths=exclude_paths)

        cand_splits_dir = cand_root / "splits"
        cand_model_dir = cand_root / "visobert"
        cand_router_path = cand_root / "routellm.json"
        cand_router_report_path = cand_root / "router_report.json"
        feedback_path = cand_root / "router_feedback.jsonl"
        cand_root.mkdir(parents=True, exist_ok=False)
        write_rows(feedback_path, feedback_pairs)

        _record_retrain_run(
            db_path,
            run_id=run_id,
            started_at=started_at,
            finished_at=None,
            status="running",
            unconsumed_gold=n_gold,
            unconsumed_silver=n_silver,
            candidate_model_dir=str(cand_model_dir),
            candidate_router_path=str(cand_router_path),
        )

        try:
            splits, split_manifest = build_incremental_splits(
                base_splits_dir,
                active_rows,
                seed=seed,
                contrast_path=contrasts_path,
                gold_eval_path=gold_path,
            )
            new_samples = [
                row for row in split_manifest["accepted_active_records"] if not row["consumed_by_run_id"]
            ]
            n_gold = sum(row["quality_tier"] == "gold" for row in new_samples)
            n_total = len(new_samples)
            n_silver = n_total - n_gold
            if not force and n_gold < min_unconsumed_gold and n_total < min_unconsumed_total:
                reason = f"SKIPPED_ELIGIBLE_BATCH_TOO_SMALL (gold={n_gold}, total={n_total})"
                _record_retrain_run(
                    db_path, run_id=run_id, started_at=started_at, finished_at=_utc_now_iso(),
                    status="skipped", unconsumed_gold=n_gold, unconsumed_silver=n_silver,
                    reason=reason, metrics={"split": split_manifest},
                )
                return {"status": "skipped", "run_id": run_id, "reason": reason}
            cand_splits_dir.mkdir(parents=True, exist_ok=True)
            for sp_name in SPLIT_NAMES:
                write_rows(cand_splits_dir / f"{sp_name}.jsonl", splits[sp_name])
            _atomic_write_json(cand_splits_dir / "manifest.json", split_manifest)

            active_prev_dir = _resolve_active_model_dir(resolved_manifest, prev_model_dir or DEFAULT_PREV_MODEL_DIR)
            cpu_budget = max(1, (os.cpu_count() or 4) // 4)

            # Step 4: Train ViSoBERT candidate (lazy import torch ONLY after batch threshold passes!)
            if train_fn is not None:
                new_report = train_fn(
                    splits_dir=cand_splits_dir,
                    contrast_path=contrasts_path,
                    output_dir=cand_model_dir,
                    epochs=epochs,
                    batch_size=batch_size,
                    lr=lr,
                    gpu_yield_ms=gpu_yield_ms,
                    cpu_threads=cpu_budget,
                    init_checkpoint=(active_prev_dir / "best_model.pt") if init_from_prev else None,
                    **({"irony_loss_weight": irony_loss_weight} if irony_loss_weight else {}),
                    seed=seed,
                )
            else:
                from .sentiment_absa import train_and_evaluate

                new_report = train_and_evaluate(
                    splits_dir=cand_splits_dir,
                    contrast_path=contrasts_path,
                    output_dir=cand_model_dir,
                    epochs=epochs,
                    batch_size=batch_size,
                    lr=lr,
                    gpu_yield_ms=gpu_yield_ms,
                    cpu_threads=cpu_budget,
                    vram_guard=True,
                    init_checkpoint=(active_prev_dir / "best_model.pt") if init_from_prev else None,
                    irony_loss_weight=irony_loss_weight,
                    seed=seed,
                )

            # Validate local quality before starting the paid teacher benchmark.
            prev_report = None
            prev_reg = new_reg = None
            regression_rows = read_rows(gold_path) if gold_path else []
            if regression_rows:
                if any(
                    row.get("quality_tier") != "gold" or row.get("label_origin") != "human_verified"
                    or (row.get("annotation") or {}).get("status") not in {"labeled", "uncertain"}
                    for row in regression_rows
                ):
                    raise ValueError("Independent regression data must contain human-verified Gold labels")
                verify_split_integrity(
                    {**splits, "test": [*splits["test"], *regression_rows]}, contrast_path=contrasts_path
                )
            if regression_rows and all((p / "best_model.pt").is_file() for p in (active_prev_dir, cand_model_dir)):
                test_path = cand_splits_dir / "test.jsonl"
                prev_report = evaluate_checkpoint(active_prev_dir, test_path, contrasts_path)
                new_report = evaluate_checkpoint(cand_model_dir, test_path, contrasts_path)
                eval_reg = regression_eval_fn or evaluate_escalated_regression_set
                metadata = {"sha256": _fingerprint(regression_rows), "method": "local-selective-0.72-v1"}
                prev_reg = {**eval_reg(active_prev_dir, regression_rows), **metadata}
                new_reg = {**eval_reg(cand_model_dir, regression_rows), **metadata}
            gate_result = evaluate_promotion_gate(
                prev_report,
                new_report,
                prev_regression=prev_reg,
                new_regression=new_reg,
            )

            if not gate_result["passed"]:
                reason = "PROMOTION_GATE_FAILED: " + "; ".join(gate_result["failures"])
                _record_retrain_run(
                    db_path,
                    run_id=run_id,
                    started_at=started_at,
                    finished_at=_utc_now_iso(),
                    status="rejected",
                    unconsumed_gold=n_gold,
                    unconsumed_silver=n_silver,
                    candidate_model_dir=str(cand_model_dir),
                    candidate_router_path=str(cand_router_path),
                    metrics={"gate": gate_result, "split_added": split_manifest["added_counts"]},
                    reason=reason,
                )
                return {
                    "status": "rejected",
                    "run_id": run_id,
                    "reason": reason,
                    "gate": gate_result,
                }

            # Step 5: Train RouteLLM candidate using frozen splits + DB real-traffic feedback pairs
            if router_fn is not None:
                router_report = router_fn(
                    model_dir=cand_model_dir,
                    splits_dir=cand_splits_dir,
                    contrasts_path=contrasts_path,
                    cache_path=teacher_cache_path,
                    out_report_path=cand_router_report_path,
                    router_out_path=cand_router_path,
                    feedback_pairs_path=feedback_path,
                    teacher_provider=teacher_provider,
                    teacher_model=teacher_model,
                    sleep_ms=teacher_sleep_ms,
                    seed=seed,
                )
            else:
                from .sentiment_router import run_step4_benchmark

                router_report = run_step4_benchmark(
                    model_dir=cand_model_dir,
                    splits_dir=cand_splits_dir,
                    contrasts_path=contrasts_path,
                    cache_path=teacher_cache_path,
                    out_report_path=cand_router_report_path,
                    router_out_path=cand_router_path,
                    feedback_pairs_path=feedback_path,
                    teacher_provider=teacher_provider,
                    teacher_model=teacher_model,
                    sleep_ms=teacher_sleep_ms,
                    seed=seed,
                )

            if router_fn is None and router_report.get("calibration_ready") is not True:
                reason = "CANDIDATE_ROUTING_NOT_VALIDATED"
                _record_retrain_run(
                    db_path, run_id=run_id, started_at=started_at, finished_at=_utc_now_iso(),
                    status="rejected", unconsumed_gold=n_gold, unconsumed_silver=n_silver,
                    reason=reason, metrics={"gate": gate_result, "router": router_report},
                )
                return {"status": "rejected", "reason": reason, "run_id": run_id}

            from .sentiment_runtime import candidate_artifact_hashes

            active = json.loads(resolved_manifest.read_text(encoding="utf-8")) if resolved_manifest.is_file() else {}
            prepared = {
                "run_id": run_id,
                "started_at": started_at,
                "previous_run_id": active.get("run_id"),
                "model_dir": str(cand_model_dir),
                "router_path": str(cand_router_path),
                "splits_dir": str(cand_splits_dir),
                "gate": gate_result,
                "router_recommendation": router_report.get("recommendation"),
                "artifacts": candidate_artifact_hashes(cand_root),
            }
            _atomic_write_json(cand_root / "prepared.json", prepared)
            _record_retrain_run(
                db_path, run_id=run_id, started_at=started_at, finished_at=None,
                status="running", unconsumed_gold=n_gold, unconsumed_silver=n_silver,
                metrics={"gate": gate_result}, reason="CANDIDATE_PREPARED",
            )
            if not promote:
                return {"status": "candidate_ready", "run_id": run_id, "gate": gate_result}

            return _finish_prepared_candidate(
                db_path=db_path, prepared=prepared, samples=new_samples, reload_url=reload_url,
                reload_token=reload_token, reload_bearer_token=reload_bearer_token, reload_fn=reload_fn,
            )
        except Exception as exc:
            _record_retrain_run(
                db_path,
                run_id=run_id,
                started_at=started_at,
                finished_at=_utc_now_iso(),
                status="failed",
                unconsumed_gold=n_gold,
                unconsumed_silver=n_silver,
                candidate_model_dir=str(cand_model_dir),
                candidate_router_path=str(cand_router_path),
                reason=f"EXCEPTION: {exc}",
            )
            raise


def main(argv: list[str] | None = None) -> int:
    load_local_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--base-splits", type=Path, default=DEFAULT_BASE_SPLITS)
    parser.add_argument("--contrasts", type=Path, default=DEFAULT_CONTRASTS)
    parser.add_argument("--gold", type=Path, default=None)
    parser.add_argument("--models-root", type=Path, default=DEFAULT_MODELS_ROOT)
    parser.add_argument("--prev-model", type=Path, default=None)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--teacher-cache", type=Path, default=DEFAULT_TEACHER_CACHE)
    parser.add_argument("--teacher-provider", default="gemini", choices=("auto", "gemini", "ollama", "openai"))
    parser.add_argument("--teacher-model", default=None)
    parser.add_argument("--teacher-sleep-ms", type=int, default=1000)
    parser.add_argument("--min-unconsumed-total", type=int, default=200)
    parser.add_argument("--min-unconsumed-gold", type=int, default=50)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--lr", type=float, default=3e-5)
    parser.add_argument("--gpu-yield-ms", type=int, default=15)
    parser.add_argument("--init-from-prev", action="store_true")
    parser.add_argument("--out-version", default=None)
    parser.add_argument("--reload-url", default=None)
    parser.add_argument("--promote", action="store_true")
    parser.add_argument("--resume-run", default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--irony-loss-weight", type=float, default=0.0)
    args = parser.parse_args(argv)

    result = run_retrain_pipeline(
        db_path=args.db,
        base_splits_dir=args.base_splits,
        contrasts_path=args.contrasts,
        gold_path=args.gold,
        models_root=args.models_root,
        prev_model_dir=args.prev_model,
        manifest_path=args.manifest,
        teacher_cache_path=args.teacher_cache,
        teacher_provider=args.teacher_provider,
        teacher_model=args.teacher_model,
        teacher_sleep_ms=args.teacher_sleep_ms,
        min_unconsumed_total=args.min_unconsumed_total,
        min_unconsumed_gold=args.min_unconsumed_gold,
        force=args.force,
        epochs=args.epochs,
        batch_size=args.batch_size,
        lr=args.lr,
        gpu_yield_ms=args.gpu_yield_ms,
        init_from_prev=args.init_from_prev,
        irony_loss_weight=args.irony_loss_weight,
        out_version=args.out_version,
        reload_url=args.reload_url,
        promote=args.promote,
        resume_run=args.resume_run,
        seed=args.seed,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] in {"promoted", "skipped", "rejected", "candidate_ready"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
