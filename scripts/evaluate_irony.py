"""Evaluate a local checkpoint without teacher calls or database access."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import time

from scripts.audit_irony_dataset import read, write_json
from scripts.review_irony_dataset import write_jsonl
from services.streaming.sentiment_pilot import FILM_ASPECTS
from services.streaming.sentiment_split import build_grouped_components


def certify_cohort(rows, manifest, input_hash, history, history_hash):
    ids = {r["id"] for r in rows}
    if (not rows or len(ids) != len(rows) or sorted(ids) != sorted(manifest["test_ids"])
            or input_hash != manifest["input_sha256"] or history_hash != manifest["history_sha256"]):
        raise ValueError("Evaluation manifest mismatch")
    for row in rows:
        votes = row.get("review_votes")
        if (row.get("split") != "test" or row.get("irony_source") != "real"
                or row.get("reviewed") is not True or row.get("label_origin") != "human_agreed"
                or not isinstance(votes, dict) or len(votes) < 2
                or any(vote.get("ironic") is not row.get("ironic") for vote in votes.values())):
            raise ValueError(f"{row['id']}: independent real review required")
    combined = [dict(row, source="independent_eval") for row in rows + history]
    for group in build_grouped_components(combined):
        if any(r["id"] in ids for r in group) and any(r["id"] not in ids for r in group):
            raise ValueError("Evaluation overlaps training history")
    return "independent_human_reviewed"


def score(rows, predictions):
    from collections import defaultdict

    lookup = {p["id"]: p for p in predictions}
    if len(lookup) != len(predictions) or len({r["id"] for r in rows}) != len(rows) or set(lookup) != {r["id"] for r in rows}:
        raise ValueError("Missing or duplicate evaluation IDs")
    groups = defaultdict(list)
    covered = errors = false_praise = high = negatives = dashboard_errors = 0
    for row in rows:
        if row["target_sentiment"] is None:
            continue
        pred = lookup[row["id"]]
        opinions = pred["opinions"] if pred["status"] == "labeled" else []
        same_aspect = [o for o in opinions if o["aspect"] == row["target_aspect"]]
        matched = {o["sentiment"] for o in same_aspect} == {row["target_sentiment"]}
        covered += pred["status"] == "labeled"
        errors += pred["status"] == "labeled" and not matched
        if row["target_sentiment"] == "negative":
            negatives += 1
            positive = [o for o in same_aspect if o["sentiment"] == "positive"]
            false_praise += bool(positive)
            high += any(o.get("confidence", 0) >= 0.90 for o in positive)
        is_praise = lambda values: any(o["aspect"] in FILM_ASPECTS and o["sentiment"] == "positive" for o in values)
        dashboard_errors += is_praise(opinions) != is_praise(row.get("annotation", {}).get("opinions", []))
        if row.get("pair_id"):
            groups[row["pair_id"]].append(matched)
    complete = [outcomes for outcomes in groups.values() if len(outcomes) == 2]
    scored = sum(row["target_sentiment"] is not None for row in rows)
    return dict(rows=len(rows), scored=scored, unscorable=len(rows) - scored, covered=covered,
                coverage=covered / scored if scored else None,
                uncertain=scored - covered, covered_errors=errors, covered_error_rate=errors / covered if covered else None,
                negative_rows=negatives, false_praise=false_praise, high_confidence_false_praise=high,
                false_praise_rate=false_praise / negatives if negatives else None, dashboard_errors=dashboard_errors,
                pairs=len(complete), pairs_correct=sum(all(p) for p in complete))


def failure_rows(rows, predictions):
    for row, pred in zip(rows, predictions):
        if row["target_sentiment"] is None:
            continue
        labels = {o["sentiment"] for o in pred["opinions"] if o["aspect"] == row["target_aspect"]}
        if labels != {row["target_sentiment"]}:
            yield (row["id"], row.get("theme", "unspecified"), row["target_aspect"], row["target_sentiment"],
                   ",".join(sorted(labels)), pred["status"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--batch", type=int, default=32)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--history", type=Path)
    args = parser.parse_args()
    import os
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    from services.streaming.sentiment_absa import collect_raw_logits, _predictions_from_raw_logits
    from services.streaming.sentiment_runtime import _build_bundle_from_disk, _materialize_local_output
    rows = read(args.input)
    if not rows or bool(args.manifest) != bool(args.history):
        parser.error("Provide a nonempty input and both manifest and history for independent evaluation")
    input_hash = hashlib.sha256(args.input.read_bytes()).hexdigest()
    source = "synthetic_unreviewed" if all(r.get("label_origin") == "synthetic_irony_v1" for r in rows) else "unverified"
    if args.manifest:
        source = certify_cohort(rows, json.loads(args.manifest.read_text(encoding="utf8")), input_hash,
                                read(args.history), hashlib.sha256(args.history.read_bytes()).hexdigest())
    args.output.mkdir(parents=True, exist_ok=True)
    bundle = _build_bundle_from_disk(args.model, args.output / "unused-router.json", args.device, warmup=True)
    if not bundle["model_version"].startswith(("visobert-absa-v2", "visobert-absa-v3")):
        raise ValueError(f"Unexpected checkpoint version {bundle['model_version']}")
    inputs = [dict(id=row["id"], text=row["text"], parent_text=row.get("parent_text", ""), source="offline_eval")
              for row in rows]
    logits = collect_raw_logits(bundle["model"], bundle["tokenizer"], inputs, batch_size=args.batch,
                                device=args.device, include_irony=bundle["irony_head"])
    a, i, u, latency = logits[:4]
    raw = _predictions_from_raw_logits(inputs, a, i, u, logit_bias=bundle["logit_bias"],
                                       temperature=bundle["temperature"])
    core = [
        dict(id=row["id"], status="uncertain" if pred["uncertain"] else "labeled",
             opinions=[dict(aspect=name, sentiment=a["label"], confidence=a["confidence"])
                       for name, a in pred["aspects"].items() if a["label"] != "none"] if not pred["uncertain"] else [])
        for row, pred in zip(rows, raw)
    ]
    runtime, durations = [], []
    for index, (row, pred) in enumerate(zip(rows, raw)):
        started = time.perf_counter()
        materialized = _materialize_local_output(row["text"], pred, bundle)
        durations.append((time.perf_counter() - started) * 1000)
        runtime.append(dict(id=row["id"], status=materialized["status"], opinions=materialized["opinions"],
                            confidence=materialized["confidence"],
                            clause_conflicts=materialized["raw_head"].get("clause_conflicts", [])))
        if bundle["irony_head"]:
            runtime[-1]["irony_probability"] = float(logits[4][index].sigmoid())
    durations.sort()
    report = dict(model_version=bundle["model_version"], source=source, method="irony_runtime_v1", irony_f1=None,
                  checkpoint_sha256=hashlib.sha256((args.model / "best_model.pt").read_bytes()).hexdigest(),
                  input_sha256=input_hash, device=args.device, batch=args.batch,
                  model_avg_ms=latency, postprocess_p50_ms=durations[len(durations)//2],
                  postprocess_p95_ms=durations[min(len(durations)-1, int(len(durations)*.95))])
    if bundle["irony_head"]:
        reviewed = [(row["ironic"], pred["irony_probability"] >= .5) for row, pred in zip(rows, runtime)
                    if row.get("reviewed") is True and type(row["ironic"]) is bool]
        tp = sum(actual and predicted for actual, predicted in reviewed)
        fp = sum(not actual and predicted for actual, predicted in reviewed)
        fn = sum(actual and not predicted for actual, predicted in reviewed)
        report.update(irony_reviewed=len(reviewed), irony_tp=tp, irony_fp=fp, irony_fn=fn,
                      irony_f1=2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None)
    for name, preds in (("model", core), ("runtime", runtime)):
        report[name] = score(rows, preds)
        lookup = {row["id"]: pred for row, pred in zip(rows, preds)}
        report[name]["themes"] = {
            theme: score(subset, [lookup[r["id"]] for r in subset])
            for theme in sorted({r.get("theme", "unspecified") for r in rows})
            for subset in [[r for r in rows if r.get("theme", "unspecified") == theme]]
        }
        write_jsonl(args.output / f"{name}_predictions.jsonl", preds)
        with (args.output / f"{name}_errors.csv").open("w", encoding="utf8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("id", "theme", "aspect", "expected", "actual", "status"))
            writer.writerows(failure_rows(rows, preds))
    write_json(args.output / "metrics.json", report)
    lines = [f"# {bundle['model_version']}", "", f"Nguồn đánh giá `{source}`. Runtime dùng hậu xử lý local.", ""]
    for name in ("model", "runtime"):
        m = report[name]
        lines.append(f"- {name} có {m['false_praise']}/{m['negative_rows']} ca chê thành khen, "
                     f"{m['pairs_correct']}/{m['pairs']} cặp đúng và {m['covered']}/{m['rows']} ca tự gán.")
    (args.output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
