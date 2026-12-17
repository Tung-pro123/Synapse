"""Export a blind review batch and reconcile independent manual labels."""
import argparse
from collections import defaultdict
import hashlib
import json
import random
from pathlib import Path

from scripts.audit_irony_dataset import OUT, SIZES, read, write_json
from services.streaming.sentiment_pilot import canonical


def blind_queue(directory, split=None, *, seed=None):
    queue = []
    for partition in (split,) if split else SIZES:
        rows = read(directory / f"{partition}.jsonl")
        candidates = defaultdict(set)
        for row in rows:
            candidates[row["family"]].add(row["pair_id"])
        rng = random.Random(f"{seed}:{partition}")
        groups = {}
        for family, pairs in sorted(candidates.items()):
            ordered = sorted(pairs)
            groups[family] = ordered[0] if seed is None else rng.choice(ordered)
        for row in rows:
            if groups[row["family"]] == row["pair_id"]:
                # Opaque IDs avoid exposing the side of a pair.
                blind_id = hashlib.sha256(row["id"].encode()).hexdigest()[:24]
                queue.append(dict(id=blind_id, text=row["text"], parent_text=row["parent_text"]))
    return sorted(queue, key=lambda row: row["id"])


def reconcile(original, submissions):
    labels = defaultdict(dict)
    for row in submissions:
        rid = row["id"]
        if row.get("assisted"):
            raise ValueError(f"{rid}: assisted labels cannot enter independent gold")
        if "item" in row and row["item"]["text"] != original[rid]["text"]:
            raise ValueError(f"{rid}: reviewed text differs from the locked queue")
        reviewer = row["reviewer"].strip()
        if not reviewer or reviewer in labels[rid]:
            raise ValueError(f"{rid}: missing or duplicate reviewer")
        ironic = row["ironic"]
        if ironic is not None and type(ironic) is not bool:
            raise ValueError(f"{rid}: invalid irony label")
        labels[rid][reviewer] = dict(ironic=ironic, reason=row["reason"],
                                     annotation=canonical(row["annotation"], original[rid]["text"]))
    reviewed, conflicts = [], []
    for rid, votes in sorted(labels.items()):
        values = list(votes.values())
        if len(values) < 2:
            continue
        if any((v["ironic"], v["annotation"]) != (values[0]["ironic"], values[0]["annotation"]) for v in values):
            conflicts.append(rid)
            continue
        target = original[rid].get("target_aspect")
        sentiments = {op["sentiment"] for op in values[0]["annotation"]["opinions"] if op["aspect"] == target}
        reviewed.append({**original[rid], **values[0],
                         "irony_source": original[rid].get("irony_source", "synthetic"),
                         "target_sentiment": next(iter(sentiments)) if len(sentiments) == 1 else None,
                         "reviewed": True, "label_origin": "human_agreed",
                         "review_version": 1, "reviewers": sorted(votes), "review_votes": votes})
    return reviewed, conflicts


def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--dataset", default=OUT, type=Path)
    parser.add_argument("--reviews", nargs="*", type=Path, default=[])
    parser.add_argument("--seed", type=int)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    original = {}
    manifest = {}
    for split in SIZES:
        queue = blind_queue(args.dataset, split, seed=args.seed)
        ids = [row["id"] for row in queue]
        write_json(args.output / f"review_{split}.json", queue)
        manifest[split] = dict(ids=ids, sha256=hashlib.sha256("\n".join(ids).encode()).hexdigest(),
                               source_sha256=hashlib.sha256((args.dataset / f"{split}.jsonl").read_bytes()).hexdigest(),
                               queue_sha256=hashlib.sha256((args.output / f"review_{split}.json").read_bytes()).hexdigest(),
                               seed=args.seed)
        selected = set(ids)
        for row in read(args.dataset / f"{split}.jsonl"):
            opaque = hashlib.sha256(row["id"].encode()).hexdigest()[:24]
            if opaque in selected:
                original[opaque] = row
    write_json(args.output / "split_manifest.json", manifest)
    write_jsonl(args.output / "review_queue.jsonl", blind_queue(args.dataset, seed=args.seed))
    if args.reviews:
        submissions = [r for path in args.reviews for r in json.loads(path.read_text(encoding="utf8"))]
        reviewed, conflicts = reconcile(original, submissions)
        write_jsonl(args.output / "reviewed.jsonl", reviewed)
        write_json(args.output / "conflicts.json", conflicts)


if __name__ == "__main__":
    main()
