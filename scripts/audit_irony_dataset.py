"""Validate the partitions on disk and write reproducible audit artifacts."""
import argparse
import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from scripts.build_irony_dataset import OUT, generate
from services.streaming.sentiment_pilot import canonical

SIZES = {"train": (7000, 70), "dev": (1000, 10), "test": (2000, 20)}


def normalize(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def validate(rows):
    ids, texts, groups, pairs = set(), set(), {}, defaultdict(list)
    for split, row in rows:
        rid = row["id"]
        try:
            if rid in ids or normalize(row["text"]) in texts:
                raise ValueError("duplicate ID or normalized text")
            if row["split"] != split or groups.setdefault(row["family"], split) != split:
                raise ValueError("partition mismatch")
            if type(row["reviewed"]) is not bool or type(row["ironic"]) is not bool:
                raise ValueError("reviewed and ironic must be booleans")
            if row["cue"] not in row["text"]:
                raise ValueError("missing cue")
            annotation = canonical(row["annotation"], row["text"])
            if not any(o["aspect"] == row["target_aspect"] and o["sentiment"] == row["target_sentiment"]
                       for o in annotation["opinions"]):
                raise ValueError("target differs from annotation")
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"{rid}: {exc}") from exc
        ids.add(rid)
        texts.add(normalize(row["text"]))
        pairs[row["pair_id"]].append(row)
    for pair, members in pairs.items():
        if (len(members) != 2 or {r["ironic"] for r in members} != {True, False}
                or len({(r["family"], r["split"]) for r in members}) != 1):
            raise ValueError(f"{pair}: invalid pair")
    return pairs


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").split("\n") if line.strip()]


def near_duplicates(rows, threshold=0.8):
    # Compare one representative per underlying cue to reduce repeated template matches.
    representatives = {}
    for _, row in sorted(rows, key=lambda item: item[1]["id"]):
        representatives.setdefault((row["family"], row["ironic"]), row)
    indexed = []
    for row in representatives.values():
        tokens = normalize(row["cue"]).split()
        grams = set(zip(tokens, tokens[1:], tokens[2:]))
        indexed.append((row, grams))
    for i, (a, left) in enumerate(indexed):
        for b, right in indexed[i + 1:]:
            if a["split"] == b["split"] or not left or not right:
                continue
            score = len(left & right) / len(left | right)
            if score >= threshold:
                yield (a["id"], b["id"], round(score, 4))


def audit(directory):
    manifest, rows = {}, []
    for split, expected in SIZES.items():
        path = directory / f"{split}.jsonl"
        part = read(path)
        families = len({r["family"] for r in part})
        if (len(part), families) != expected:
            raise ValueError(f"{split}: unexpected number of rows or families")
        manifest[split] = dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), rows=len(part),
                               families=families, reviewed=sum(r["reviewed"] is True for r in part))
        rows.extend((split, row) for row in part)
    pairs = validate(rows)
    expected = {r["id"]: r for r in generate()}
    for _, row in rows:
        if expected.get(row["id"]) != row:
            raise ValueError(f"{row['id']}: differs from generator")
    sources = {}
    for path in sorted(directory.parent.glob("synapse_authored*.jsonl")):
        prior = {normalize(r["text"]) for r in read(path)}
        sources[path.name] = sum(normalize(r["text"]) in prior for _, r in rows)
    suspects = list(near_duplicates(rows))
    return manifest, dict(pairs=len(pairs), reviewed_rate=sum(r["reviewed"] for _, r in rows) / len(rows),
                          themes=Counter(r["theme"] for _, r in rows),
                          sentiments=Counter(r["target_sentiment"] for _, r in rows),
                          irony=Counter(str(r["ironic"]) for _, r in rows), compared_sources=sources,
                          cue_trigram_jaccard_threshold=0.8, suspects=len(suspects)), suspects


def write_json(path, content):
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=OUT)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest, report, suspects = audit(args.dataset)
    args.output.mkdir(parents=True, exist_ok=True)
    write_json(args.output / "dataset_manifest.json", manifest)
    write_json(args.output / "audit.json", report)
    with (args.output / "suspects.csv").open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("left_id", "right_id", "jaccard"))
        writer.writerows(suspects)


if __name__ == "__main__":
    main()
