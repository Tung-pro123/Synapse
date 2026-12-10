"""Build the local three-source sentiment corpus before allocating train/test splits."""

import argparse
from collections import Counter
import csv
import hashlib
from pathlib import Path
import unicodedata

from .data_io import read_rows, write_rows
from .sentiment_pilot import canonical, FILM_ASPECTS, POLARITIES


def text_key(text):
    normalized = " ".join(unicodedata.normalize("NFC", text).casefold().split())
    return hashlib.sha256(normalized.encode()).hexdigest()


def prepare(movie_csv, pilot, authored):
    records = []
    with movie_csv.open(encoding="utf-8-sig", newline="") as handle:
        for line, row in enumerate(csv.DictReader(handle), 2):
            labels = {aspect: row[aspect] for aspect in FILM_ASPECTS}
            invalid = {k: v for k, v in labels.items() if v not in (*POLARITIES, "none")}
            for k in invalid:
                labels[k] = None
            records.append(dict(id=f"vimovie:{line}:{row['comment_id']}", source="vimovieabsa",
                                upstream_id=row["comment_id"], platform=row["source"], text=row["text"],
                                parent_text=None, aspect_labels=labels, invalid_labels=invalid, annotation=None,
                                label_origin="upstream", family=None, derived_from=None))
    btc_ids = set()
    for row in read_rows(pilot):
        item = row["item"]
        if item["source"] == "film_community":
            continue
        if item["source"] != "btc_synthetic" or row.get("origin") != "machine_draft":
            raise ValueError(f"Unexpected pilot provenance: {row['id']}")
        btc_ids.add(item["id"])
        records.append(dict(id=item["id"], source="btc_synthetic", text=item["text"],
                            film_id=item["film_id"], parent_id=item["parent_id"], parent_text=item["parent_text"],
                            aspect_labels=None, annotation=canonical(row["annotation"], item["text"]),
                            label_origin="codex_draft", family=None, derived_from=None))
    for row in read_rows(authored):
        parent = row["derived_from"]
        if parent is not None and parent not in btc_ids:
            raise ValueError(f"Missing source comment for {row['id']}: {parent}")
        records.append(dict(id=row["id"], source="synapse_authored", text=row["text"],
                            parent_text=row["parent_text"], aspect_labels=None,
                            annotation=canonical(row["annotation"], row["text"]), label_origin="codex_authored",
                            family=row["family"], derived_from=parent))
    ids = set()
    for row in records:
        if row["id"] in ids or not row["text"].strip():
            raise ValueError(f"Duplicate ID or missing text: {row['id']}")
        ids.add(row["id"])
        row["text_key"] = text_key(row["text"])
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vimovie", type=Path, required=True)
    parser.add_argument("--pilot", type=Path, required=True)
    parser.add_argument("--authored", type=Path, default=Path("data/sentiment/synapse_authored_v1.jsonl"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.suffix.lower() != ".jsonl" or args.out.resolve() in {
        path.resolve() for path in (args.vimovie, args.pilot, args.authored)
    }:
        parser.error("Choose a separate JSONL output file")
    rows = prepare(args.vimovie, args.pilot, args.authored)
    write_rows(args.out, rows)
    print(dict(Counter(row["source"] for row in rows)))


if __name__ == "__main__":
    main()
