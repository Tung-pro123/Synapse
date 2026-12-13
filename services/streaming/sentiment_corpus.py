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


def _ingest_pilot_rows(path: Path, btc_ids: set[str], records: list[dict], *, film_titles: list[str] | None = None) -> None:
    from .sentiment_expand import btc_core_skeleton, btc_family_id

    for row in read_rows(path):
        if "item" in row:
            item = row["item"]
            if item["source"] == "film_community":
                continue
            if item["source"] != "btc_synthetic" or row.get("origin") != "machine_draft":
                raise ValueError(f"Unexpected pilot provenance: {row['id']}")
            btc_ids.add(item["id"])
            family = row.get("family")
            if family is None and film_titles is not None:
                core = btc_core_skeleton(item["text"], film_titles)
                if core:
                    family = btc_family_id(core)
            records.append(dict(
                id=item["id"],
                source="btc_synthetic",
                text=item["text"],
                film_id=item["film_id"],
                parent_id=item["parent_id"],
                parent_text=item["parent_text"],
                aspect_labels=None,
                annotation=canonical(row["annotation"], item["text"]),
                label_origin="codex_draft",
                family=family,
                derived_from=None,
            ))
        else:
            if row.get("source") != "btc_synthetic":
                raise ValueError(f"Unexpected curated pilot provenance: {row.get('id')}")
            btc_ids.add(row["id"])
            family = row.get("family")
            if family is None and film_titles is not None:
                core = btc_core_skeleton(row["text"], film_titles)
                if core:
                    family = btc_family_id(core)
            records.append(dict(
                id=row["id"],
                source="btc_synthetic",
                text=row["text"],
                film_id=row.get("film_id"),
                parent_id=row.get("parent_id"),
                parent_text=row.get("parent_text", ""),
                aspect_labels=None,
                annotation=canonical(row["annotation"], row["text"]),
                label_origin=row.get("label_origin", "codex_curated"),
                family=family,
                derived_from=row.get("derived_from"),
            ))


def prepare(movie_csv, pilot, authored, *, extra_pilots=(), extra_authored=(), extra_active=(), group_btc_by_core: bool = False):
    film_titles = None
    if group_btc_by_core:
        from .sentiment_expand import load_film_titles
        film_titles = load_film_titles()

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
    pilot_paths = [pilot, *extra_pilots]
    for p_path in pilot_paths:
        _ingest_pilot_rows(Path(p_path), btc_ids, records, film_titles=film_titles)

    authored_paths = [authored, *extra_authored]
    for a_path in authored_paths:
        for row in read_rows(Path(a_path)):
            parent = row.get("derived_from")
            if parent is not None and parent not in btc_ids:
                raise ValueError(f"Missing source comment for {row['id']}: {parent}")
            records.append(dict(id=row["id"], source="synapse_authored", text=row["text"],
                                parent_text=row.get("parent_text", ""), aspect_labels=None,
                                annotation=canonical(row["annotation"], row["text"]),
                                label_origin=row.get("label_origin", "codex_authored"),
                                family=row.get("family"), derived_from=parent))

    for act_path in extra_active:
        for row in read_rows(Path(act_path)):
            item = row.get("item") if isinstance(row.get("item"), dict) else row
            text = str(item.get("text") or "").strip()
            ann_raw = row.get("annotation")
            if not text or not isinstance(ann_raw, dict):
                continue
            if row.get("origin") == "machine_draft" or row.get("label_origin") == "machine_draft":
                continue
            src = str(row.get("source") or item.get("source") or "active_learning")
            records.append(dict(
                id=str(row.get("id") or item.get("id")),
                source=src,
                film_id=row.get("film_id") or item.get("film_id"),
                parent_id=row.get("parent_id") or item.get("parent_id"),
                upstream_message_id=row.get("upstream_message_id"),
                conversation_id=row.get("conversation_id") or item.get("conversation_id"),
                text=text,
                parent_text=str(row.get("parent_text") or item.get("parent_text") or ""),
                aspect_labels=None,
                annotation=canonical(ann_raw, text),
                label_origin=str(row.get("label_origin") or "human_verified"),
                quality_tier=str(row.get("quality_tier") or ("silver" if str(row.get("label_origin") or "") in {"gemini_silver", "gemini_escalated"} else "gold")),
                sample_weight=float(row.get("sample_weight") or (0.35 if str(row.get("label_origin") or "") in {"gemini_silver", "gemini_escalated"} else 1.0)),
                family=row.get("family"),
                derived_from=row.get("derived_from"),
            ))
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
    parser.add_argument("--extra-pilot", type=Path, action="append", default=[])
    parser.add_argument("--authored", type=Path, default=Path("data/sentiment/synapse_authored_v1.jsonl"))
    parser.add_argument("--extra-authored", type=Path, action="append", default=[])
    parser.add_argument("--extra-active", type=Path, action="append", default=[])
    parser.add_argument("--group-btc-by-core", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    inputs = [args.vimovie, args.pilot, args.authored, *args.extra_pilot, *args.extra_authored, *args.extra_active]
    if args.out.suffix.lower() != ".jsonl" or args.out.resolve() in {path.resolve() for path in inputs}:
        parser.error("Choose a separate JSONL output file")
    rows = prepare(
        args.vimovie,
        args.pilot,
        args.authored,
        extra_pilots=args.extra_pilot,
        extra_authored=args.extra_authored,
        extra_active=args.extra_active,
        group_btc_by_core=bool(args.group_btc_by_core or args.extra_pilot),
    )
    write_rows(args.out, rows)
    print(dict(Counter(row["source"] for row in rows)))


if __name__ == "__main__":
    main()
