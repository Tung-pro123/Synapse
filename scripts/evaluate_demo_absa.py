"""Compare local ABSA backends on fixed cases without provider calls or training."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from statistics import median


def score_predictions(cases, predictions):
    if not cases or len(cases) != len(predictions):
        raise ValueError("Each case requires exactly one prediction")
    expected_counts, predicted_counts, matched_counts = Counter(), Counter(), Counter()
    exact = false_praise = missed_playback = review = 0
    latency = []
    for case, prediction in zip(cases, predictions):
        expected = case["expected"]
        want = set(expected["labels"]) | {f"intent:{value}" for value in expected["intents"]}
        got = {f"{op['aspect']}:{op['sentiment']}" for op in prediction["opinions"]}
        got |= {f"intent:{value}" for value in prediction["intents"]}
        if expected.get("status") == "uncertain":
            want.add("status:uncertain")
        if prediction["status"] == "uncertain":
            got.add("status:uncertain")
        expected_counts.update(want)
        predicted_counts.update(got)
        matched_counts.update(want & got)
        exact += want == got
        want_praise = any(label.endswith(":positive") and not label.startswith("playback:") for label in want)
        got_praise = any(label.endswith(":positive") and not label.startswith("playback:") for label in got)
        false_praise += got_praise and not want_praise
        missed_playback += "playback:negative" in want and "playback:negative" not in got
        review += prediction["status"] == "uncertain" or prediction.get("confidence", 1) < 0.72
        latency.append(float(prediction["latency_ms"]))
    return {
        "cases": len(cases), "exact_match_rate": exact / len(cases), "false_film_praise": false_praise,
        "playback_missed": missed_playback, "review_rate": review / len(cases),
        "warm_latency_ms": {"p50": median(latency), "p95": sorted(latency)[math.ceil(len(latency) * .95) - 1]},
        "by_label": {
            label: {"expected": expected_counts[label], "predicted": predicted_counts[label],
                    "precision": matched_counts[label] / predicted_counts[label] if predicted_counts[label] else None,
                    "recall": matched_counts[label] / expected_counts[label] if expected_counts[label] else None}
            for label in sorted(expected_counts.keys() | predicted_counts.keys())
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path("data/eval/demo_absa_contrasts.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, default=Path("tmp/sentiment-models/visobert-absa-v2"))
    args = parser.parse_args()
    raw = args.cases.read_bytes()
    dataset = json.loads(raw)
    cases = dataset["cases"]
    unique = {(case["text"].strip().casefold(), case.get("parent_text", "").strip().casefold()) for case in cases}
    if len(unique) != len(cases) or len({case["id"] for case in cases}) != len(cases):
        parser.error("Duplicate case ID or comment/context pair")
    if dataset["kind"] == "human_reviewed":
        for case in cases:
            reviews = case.get("independent_reviews", [])
            if len({r["reviewer"] for r in reviews if r["reviewer"].strip()}) < 2 or not case.get("adjudicated_by"):
                parser.error(f"Case {case['id']} requires two named reviews and adjudication")
            if any("expected" not in review for review in reviews):
                parser.error(f"Case {case['id']} requires the original independent labels")
    elif dataset["kind"] != "authored_development":
        parser.error("Unknown dataset kind")
    if not (args.model_dir / "best_model.pt").is_file():
        parser.error("Local ViSoBERT checkpoint is missing")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", SYNAPSE_ABSA_TEACHER_ENABLED="0",
                      OMP_NUM_THREADS="2", MKL_NUM_THREADS="2")
    from services.streaming.sentiment_runtime import analyze_comment_absa
    report = {"dataset_kind": dataset["kind"], "sha256": sha256(raw).hexdigest(), "backends": {},
              "hybrid_evaluated_cases": 0}
    for name, enabled in (("rules", False), ("visobert_cpu", True)):
        os.environ["SYNAPSE_ABSA_ENABLED"] = "1" if enabled else "0"

        def predict(case):
            return analyze_comment_absa(case["text"], parent_text=case.get("parent_text", ""),
                                        comment_id=case["id"], model_dir=args.model_dir, device="cpu",
                                        allow_llm=False)

        warmup = predict({"id": "warmup", "text": "Chào mọi người"})
        if enabled and warmup["routing"] == "fallback_deterministic":
            parser.error("ViSoBERT failed to load, no comparison produced")
        predictions = [predict(case) for case in cases]
        report["backends"][name] = {
            "model_version": warmup["model_version"], "cold_probe_ms": warmup["latency_ms"],
            "metrics": score_predictions(cases, predictions),
            "results": [{"id": case["id"], "expected": case["expected"], "prediction": prediction}
                        for case, prediction in zip(cases, predictions)],
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
    print(args.output)


if __name__ == "__main__":
    main()
