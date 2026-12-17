"""Reproducible leak-free grouped split builder & baseline evaluator for Synapse sentiment corpus."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import random
import unicodedata
from typing import Any

from .classification import classify_review
from .data_io import read_rows, write_rows
from .sentiment_pilot import ASPECTS, FILM_ASPECTS, INTENTS, POLARITIES

SPLIT_NAMES = ("train", "validation", "test")
UPSTREAM_PROVENANCE_NOTE = (
    "Synapse reproducible grouped split v1 (checked AlyThien/ViMovieABSA@"
    "2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18: only final_dataset.csv exists upstream, "
    "with no official train/validation/test ID list)."
)


class _UnionFind:
    """Iterative disjoint-set structure for linking related corpus records."""

    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, x: int) -> int:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def normalized_text_key(text: str, strip_word_sep: bool = False) -> str:
    """Hash whitespace- and case-normalized NFC text to detect duplicates/overlaps."""
    raw = unicodedata.normalize("NFC", str(text or ""))
    if strip_word_sep:
        raw = raw.replace("_", " ")
    cleaned = " ".join(raw.casefold().split())
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


SYNAPSE_OPERATIONAL_SOURCES = {
    "btc_synthetic",
    "synapse_authored",
    "active_learning",
    "film_community",
    "appstore_vn",
    "playstore_vn",
    "youtube_comment",
}


def _source_bucket(group: list[dict[str, Any]]) -> str:
    sources = {row["source"] for row in group}
    return "synapse_btc" if (sources & SYNAPSE_OPERATIONAL_SOURCES) else "vimovieabsa"


def _row_stratify_tags(row: dict[str, Any]) -> list[str]:
    """Return balanced multi-label tags used only for stratified group allocation."""
    tags: list[str] = []
    aspect_labels = row.get("aspect_labels")
    if isinstance(aspect_labels, dict):
        has_any_active = False
        for aspect in FILM_ASPECTS:
            val = aspect_labels.get(aspect)
            if val in POLARITIES:
                tags.append(f"{aspect}:{val}")
                has_any_active = True
        if not has_any_active:
            tags.append("vimovie:all_none")

    ann = row.get("annotation")
    if isinstance(ann, dict):
        if ann.get("status") == "uncertain":
            tags.append("status:uncertain")
        for intent in ann.get("intents") or []:
            tags.append(f"intent:{intent}")
        for op in ann.get("opinions") or []:
            tags.append(f"op:{op.get('aspect')}:{op.get('sentiment')}")
    return tags or [f"source:{row['source']}"]


def build_grouped_components(records: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group related records via text_key, upstream_id, conversation_id, parent_id, family, and derived_from."""
    uf = _UnionFind(len(records))
    idx_by_id: dict[str, int] = {}
    idx_by_text_key: dict[str, list[int]] = defaultdict(list)
    idx_by_upstream_id: dict[str, list[int]] = defaultdict(list)
    idx_by_family: dict[tuple[str, str], list[int]] = defaultdict(list)
    idx_by_conversation_id: dict[str, list[int]] = defaultdict(list)

    for idx, row in enumerate(records):
        rid = str(row["id"])
        if rid in idx_by_id:
            raise ValueError(f"Duplicate corpus id: {rid}")
        idx_by_id[rid] = idx

        tk = str(row.get("text_key") or normalized_text_key(row["text"]))
        idx_by_text_key[tk].append(idx)

        plain_text = normalized_text_key(row["text"], strip_word_sep=True)
        if tk != plain_text:
            idx_by_text_key[plain_text].append(idx)
        for identifier in {row.get("upstream_id"), row.get("upstream_message_id")} - {None, ""}:
            idx_by_upstream_id[str(identifier)].append(idx)

        fam = row.get("family")
        if fam:
            idx_by_family[(str(row["source"]), str(fam))].append(idx)

        conv_id = str(row.get("conversation_id") or "").strip()
        if conv_id:
            idx_by_conversation_id[conv_id].append(idx)

    for bucket in (idx_by_text_key, idx_by_upstream_id, idx_by_family, idx_by_conversation_id):
        for indices in bucket.values():
            first = indices[0]
            for other in indices[1:]:
                uf.union(first, other)

    for idx, row in enumerate(records):
        derived = row.get("derived_from")
        if derived and str(derived) in idx_by_id:
            uf.union(idx, idx_by_id[str(derived)])

        parent_id = row.get("parent_id")
        if parent_id:
            pid = str(parent_id)
            for candidate in (pid, f"{row['source']}:{pid}"):
                if candidate in idx_by_id:
                    uf.union(idx, idx_by_id[candidate])

    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for idx, row in enumerate(records):
        grouped[uf.find(idx)].append(row)

    # Sort deterministically so group ordering never depends on dict insertion quirks
    components = [sorted(grp, key=lambda r: str(r["id"])) for grp in grouped.values()]
    components.sort(key=lambda grp: (-len(grp), str(grp[0]["id"])))
    return components


def _validate_ratios(ratios: tuple[float, float, float]) -> tuple[float, float, float]:
    if len(ratios) != 3 or any(r <= 0 for r in ratios):
        raise ValueError(f"Expected 3 positive split ratios, got {ratios!r}")
    total = float(sum(ratios))
    return (ratios[0] / total, ratios[1] / total, ratios[2] / total)


def _allocate_bucket_groups(
    groups: list[list[dict[str, Any]]],
    ratios: tuple[float, float, float],
    rng: random.Random,
) -> dict[str, list[list[dict[str, Any]]]]:
    """Assign atomic groups to train/validation/test minimizing multi-label and size deficit."""
    probs = _validate_ratios(ratios)
    if not groups:
        return {name: [] for name in SPLIT_NAMES}

    total_rows = sum(len(g) for g in groups)
    target_rows = {name: total_rows * p for name, p in zip(SPLIT_NAMES, probs)}

    label_totals: Counter[str] = Counter()
    group_infos: list[tuple[list[dict[str, Any]], Counter[str], int]] = []
    for g in groups:
        counts: Counter[str] = Counter()
        for row in g:
            for tag in set(_row_stratify_tags(row)):
                counts[tag] += 1
        label_totals.update(counts)
        group_infos.append((g, counts, len(g)))

    # Process larger multi-row / rare-label groups first; randomized tie-breaks ensure reproducibility by seed
    shuffled_order = list(range(len(group_infos)))
    rng.shuffle(shuffled_order)
    tie_rank = {idx: pos for pos, idx in enumerate(shuffled_order)}

    def group_priority(idx: int) -> tuple[float, int]:
        _, counts, sz = group_infos[idx]
        rarity = min((label_totals[tag] for tag in counts), default=total_rows)
        # Prioritize rare-label groups among singletons, keeping multi-row clusters balanced too
        return (-(rarity - sz * 2.0), tie_rank[idx])

    ordered_indices = sorted(range(len(group_infos)), key=group_priority)

    split_rows = {name: 0 for name in SPLIT_NAMES}
    split_labels = {name: Counter() for name in SPLIT_NAMES}
    assigned: dict[str, list[list[dict[str, Any]]]] = {name: [] for name in SPLIT_NAMES}

    for idx in ordered_indices:
        g, g_counts, g_len = group_infos[idx]
        best_split = SPLIT_NAMES[0]
        best_score = -1e18
        for name, target_ratio in zip(SPLIT_NAMES, probs):
            # Normalized label deficit + row count deficit
            row_deficit = (target_rows[name] - split_rows[name]) / max(target_rows[name], 1.0)
            label_deficit = 0.0
            for tag, cnt in g_counts.items():
                desire = max(label_totals[tag] * target_ratio, 0.25)
                current = split_labels[name][tag]
                label_deficit += (desire - current) / desire * cnt
            jitter = rng.random() * 1e-6
            score = label_deficit * 2.0 + row_deficit + jitter
            if score > best_score:
                best_score = score
                best_split = name

        assigned[best_split].append(g)
        split_rows[best_split] += g_len
        split_labels[best_split].update(g_counts)

    return assigned


def verify_split_integrity(
    splits: dict[str, list[dict[str, Any]]],
    contrast_path: Path | None = None,
) -> dict[str, Any]:
    """Verify zero cross-split leakage across IDs, texts, upstream IDs, families, parent links & contrasts."""
    id_to_split: dict[str, str] = {}
    sets_by_split: dict[str, dict[str, set[Any]]] = {
        name: {
            "ids": set(),
            "text_keys": set(),
            "plain_text_keys": set(),
            "upstream_ids": set(),
            "families": set(),
            "conversation_ids": set(),
            "parent_links": set(),
            "derived_links": set(),
        }
        for name in SPLIT_NAMES
    }

    for name in SPLIT_NAMES:
        bucket = sets_by_split[name]
        for row in splits[name]:
            rid = str(row["id"])
            if rid in id_to_split:
                raise ValueError(f"Record {rid} assigned to both {id_to_split[rid]} and {name}")
            id_to_split[rid] = name
            bucket["ids"].add(rid)
            bucket["text_keys"].add(str(row.get("text_key") or normalized_text_key(row["text"])))
            bucket["plain_text_keys"].add(normalized_text_key(row["text"], strip_word_sep=True))
            for identifier in {row.get("upstream_id"), row.get("upstream_message_id")} - {None, ""}:
                bucket["upstream_ids"].add(str(identifier))
            if row.get("family"):
                bucket["families"].add((str(row["source"]), str(row["family"])))
            conv_id = str(row.get("conversation_id") or "").strip()
            if conv_id:
                bucket["conversation_ids"].add(conv_id)
            if row.get("derived_from"):
                bucket["derived_links"].add(str(row["derived_from"]))
            if row.get("parent_id"):
                bucket["parent_links"].add(str(row["parent_id"]))
                bucket["parent_links"].add(f"{row['source']}:{row['parent_id']}")

    checks: dict[str, bool] = {}
    for key_name in ("ids", "text_keys", "plain_text_keys", "upstream_ids", "families", "conversation_ids"):
        overlaps = (
            (sets_by_split["train"][key_name] & sets_by_split["validation"][key_name])
            | (sets_by_split["train"][key_name] & sets_by_split["test"][key_name])
            | (sets_by_split["validation"][key_name] & sets_by_split["test"][key_name])
        )
        if overlaps:
            raise ValueError(f"Split leakage detected on {key_name}: {sorted(map(str, overlaps))[:5]}")
        checks[f"disjoint_{key_name}"] = True

    for name in SPLIT_NAMES:
        for ref in sets_by_split[name]["derived_links"] | sets_by_split[name]["parent_links"]:
            if ref in id_to_split and id_to_split[ref] != name:
                raise ValueError(f"Cross-split link {ref} ({id_to_split[ref]}) referenced from {name}")
    checks["disjoint_parent_and_derived_links"] = True

    contrast_overlap_ids: list[str] = []
    contrast_count = 0
    if contrast_path is not None and Path(contrast_path).exists():
        contrast_rows = read_rows(contrast_path)
        contrast_count = len(contrast_rows)
        contrast_keys = {
            normalized_text_key(r["text"], strip_word_sep=True)
            for r in contrast_rows
            if r.get("text")
        }
        for name in SPLIT_NAMES:
            for row in splits[name]:
                if normalized_text_key(row["text"], strip_word_sep=True) in contrast_keys:
                    contrast_overlap_ids.append(f"{name}:{row['id']}")
        if contrast_overlap_ids:
            raise ValueError(f"Contrast set overlaps corpus split rows: {contrast_overlap_ids[:5]}")

    checks["disjoint_from_contrast_sets"] = True
    return {
        "checks": checks,
        "contrast_cases_checked": contrast_count,
        "contrast_overlaps": contrast_overlap_ids,
    }


def summarize_split_labels(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute source counts, 7-aspect sentiment distributions, and intent counts for a split."""
    by_source = Counter(row["source"] for row in records)
    distinct_text_keys = len({row.get("text_key") or normalized_text_key(row["text"]) for row in records})
    aspect_counts: dict[str, dict[str, int]] = {
        aspect: {k: 0 for k in (*POLARITIES, "none", "missing")} for aspect in ASPECTS
    }
    intent_counts: Counter[str] = Counter()

    for row in records:
        aspect_labels = row.get("aspect_labels")
        ann = row.get("annotation")
        seen_op_aspects: dict[str, str] = {}
        if isinstance(ann, dict):
            if ann.get("status") == "uncertain":
                intent_counts["uncertain"] += 1
            for intent in ann.get("intents") or []:
                intent_counts[intent] += 1
            for op in ann.get("opinions") or []:
                asp = op.get("aspect")
                sent = op.get("sentiment")
                if asp in ASPECTS and sent in POLARITIES:
                    # Record strongest occurrence if both exist; preserve presence counts per comment
                    seen_op_aspects[asp] = sent

        for aspect in ASPECTS:
            if isinstance(aspect_labels, dict) and aspect in FILM_ASPECTS:
                val = aspect_labels.get(aspect)
                if val in (*POLARITIES, "none"):
                    aspect_counts[aspect][val] += 1
                else:
                    aspect_counts[aspect]["missing"] += 1
            elif isinstance(ann, dict):
                if aspect in seen_op_aspects:
                    aspect_counts[aspect][seen_op_aspects[aspect]] += 1
                elif ann.get("status") == "labeled":
                    aspect_counts[aspect]["none"] += 1
                else:
                    aspect_counts[aspect]["missing"] += 1
            else:
                aspect_counts[aspect]["missing"] += 1

    return {
        "total_records": len(records),
        "distinct_text_keys": distinct_text_keys,
        "by_source": dict(sorted(by_source.items())),
        "aspect_counts": aspect_counts,
        "intent_counts": {k: intent_counts[k] for k in (*INTENTS, "uncertain") if intent_counts[k]},
    }


def split_corpus(
    records: list[dict[str, Any]],
    *,
    seed: int = 42,
    ratios: tuple[float, float, float] = (0.8, 0.1, 0.1),
    synapse_ratios: tuple[float, float, float] = (0.6, 0.2, 0.2),
    contrast_path: Path | None = None,
    corpus_sha256: str | None = None,
    preserve_splits_dir: Path | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Split corpus into leak-free reproducible train/validation/test splits and return manifest."""
    components = build_grouped_components(records)
    rng = random.Random(seed)

    preserved_id_to_split: dict[str, str] = {}
    if preserve_splits_dir is not None:
        for sp_name in SPLIT_NAMES:
            sp_file = Path(preserve_splits_dir) / f"{sp_name}.jsonl"
            if sp_file.exists():
                for row in read_rows(sp_file):
                    preserved_id_to_split[str(row["id"])] = sp_name

    def _partition_bucket(groups: list[list[dict[str, Any]]], bucket_ratios: tuple[float, float, float]) -> dict[str, list[list[dict[str, Any]]]]:
        pinned: dict[str, list[list[dict[str, Any]]]] = {n: [] for n in SPLIT_NAMES}
        unpinned: list[list[dict[str, Any]]] = []
        for grp in groups:
            touched = {preserved_id_to_split[str(r["id"])] for r in grp if str(r["id"]) in preserved_id_to_split}
            locked = {r["locked_split"] for r in grp if "locked_split" in r}
            if locked:
                if len(locked | touched) != 1 or not locked <= set(SPLIT_NAMES):
                    raise ValueError(f"Conflicting locked partition for {grp[0]['id']}")
                pinned[next(iter(locked))].append(grp)
                continue
            if not touched:
                unpinned.append(grp)
            elif "test" in touched:
                pinned["test"].append(grp)
            elif "validation" in touched:
                pinned["validation"].append(grp)
            else:
                pinned["train"].append(grp)
        alloc = _allocate_bucket_groups(unpinned, bucket_ratios, rng) if unpinned else {n: [] for n in SPLIT_NAMES}
        return {n: pinned[n] + alloc[n] for n in SPLIT_NAMES}

    vimovie_groups = [g for g in components if _source_bucket(g) == "vimovieabsa"]
    synapse_groups = [g for g in components if _source_bucket(g) == "synapse_btc"]

    alloc_vm = _partition_bucket(vimovie_groups, ratios)
    alloc_syn = _partition_bucket(synapse_groups, synapse_ratios)

    splits: dict[str, list[dict[str, Any]]] = {}
    group_counts: dict[str, int] = {}
    for name in SPLIT_NAMES:
        combined_groups = alloc_vm[name] + alloc_syn[name]
        group_counts[name] = len(combined_groups)
        flat = [dict(row, split=name) for grp in combined_groups for row in grp]
        flat.sort(key=lambda r: (0 if r["source"] != "vimovieabsa" else 1, str(r["id"])))
        splits[name] = flat

    integrity = verify_split_integrity(splits, contrast_path=contrast_path)

    manifest = {
        "split_version": "synapse_grouped_split_v2" if preserve_splits_dir else "synapse_grouped_split_v1",
        "provenance_note": UPSTREAM_PROVENANCE_NOTE,
        "preserve_splits_dir": str(preserve_splits_dir) if preserve_splits_dir else None,
        "seed": seed,
        "ratios": {"vimovieabsa": list(_validate_ratios(ratios)), "synapse_btc": list(_validate_ratios(synapse_ratios))},
        "corpus_sha256": corpus_sha256,
        "total_records": len(records),
        "total_groups": len(components),
        "integrity": integrity,
        "splits": {
            name: {
                "distinct_groups": group_counts[name],
                **summarize_split_labels(splits[name]),
            }
            for name in SPLIT_NAMES
        },
        "ids_by_split": {name: [str(r["id"]) for r in splits[name]] for name in SPLIT_NAMES},
    }
    return splits, manifest


def build_incremental_splits(
    frozen_splits_dir: Path,
    new_records: list[dict[str, Any]],
    *,
    seed: int = 42,
    val_ratio: float = 0.15,
    contrast_path: Path | None = None,
    gold_eval_path: Path | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Keep frozen test.jsonl 100% immutable and allocate unseen active-learning groups into train/validation."""
    frozen_dir = Path(frozen_splits_dir)
    base_train = [dict(r) for r in read_rows(frozen_dir / "train.jsonl")]
    base_val = [dict(r) for r in read_rows(frozen_dir / "validation.jsonl")]
    frozen_test = [dict(r) for r in read_rows(frozen_dir / "test.jsonl")]

    test_guard_ids: set[str] = set()
    test_guard_tks: set[str] = set()
    test_guard_plain_tks: set[str] = set()
    test_guard_upstream: set[str] = set()
    test_guard_convs: set[str] = set()
    test_guard_families: set[tuple[str, str]] = set()

    gold_rows = read_rows(gold_eval_path) if gold_eval_path and Path(gold_eval_path).exists() else []
    for row in [*frozen_test, *gold_rows]:
        test_guard_ids.add(str(row["id"]))
        test_guard_tks.add(str(row.get("text_key") or normalized_text_key(row["text"])))
        test_guard_plain_tks.add(normalized_text_key(row["text"], strip_word_sep=True))
        if row.get("upstream_id"):
            test_guard_upstream.add(str(row["upstream_id"]))
        if row.get("upstream_message_id"):
            test_guard_upstream.add(str(row["upstream_message_id"]))
        conv = str(row.get("conversation_id") or "").strip()
        if conv:
            test_guard_convs.add(conv)
        if row.get("parent_id"):
            test_guard_ids.add(str(row["parent_id"]))
        if row.get("derived_from"):
            test_guard_ids.add(str(row["derived_from"]))
        if row.get("family"):
            test_guard_families.add((str(row["source"]), str(row["family"])))

    for extra_guard_path in (contrast_path, gold_eval_path):
        if extra_guard_path is not None and Path(extra_guard_path).exists():
            for row in read_rows(Path(extra_guard_path)):
                txt = str(row.get("text") or (row.get("item") or {}).get("text") or "").strip()
                if txt:
                    test_guard_tks.add(normalized_text_key(txt))
                    test_guard_plain_tks.add(normalized_text_key(txt, strip_word_sep=True))

    # Index existing train/validation rows for in-place Gold upgrades & conversation pinning
    existing_text_splits: dict[str, set[str]] = defaultdict(set)
    existing_by_split = {"train": base_train, "validation": base_val}
    existing_lookup: dict[str, tuple[str, int]] = {}
    existing_conv_split: dict[str, str] = {}
    existing_family_split: dict[tuple[str, str], str] = {}
    existing_id_split: dict[str, str] = {}

    for sp_name, rows in existing_by_split.items():
        for idx, row in enumerate(rows):
            rid = str(row["id"])
            tk = str(row.get("text_key") or normalized_text_key(row["text"]))
            ptk = normalized_text_key(row["text"], strip_word_sep=True)
            existing_id_split[rid] = sp_name
            existing_lookup[f"id:{rid}"] = (sp_name, idx)
            parent_key = normalized_text_key(str(row.get("parent_text") or ""), strip_word_sep=True)
            existing_lookup[f"context:{ptk}:{parent_key}"] = (sp_name, idx)
            existing_text_splits[ptk].add(sp_name)
            if row.get("upstream_message_id"):
                existing_lookup[f"umsg:{row['upstream_message_id']}"] = (sp_name, idx)
            conv = str(row.get("conversation_id") or "").strip()
            if conv:
                existing_conv_split[conv] = sp_name
            if row.get("family"):
                existing_family_split[(str(row["source"]), str(row["family"]))] = sp_name

    silver_origins = {"gemini_silver", "gemini_escalated", "codex_draft", "machine_draft"}
    gold_origins = {"human_verified", "human_agreed", "human_single", "human_gold"}

    blocked_leakage_ids: list[str] = []
    upgraded_in_place_ids: list[str] = []
    skipped_duplicate_ids: list[str] = []
    candidate_new: list[dict[str, Any]] = []
    seen_new_ids: set[str] = set()
    seen_new_contexts: set[tuple[str, str]] = set()
    accepted_records: list[dict[str, Any]] = []

    # Exclude entire connected components when one member touches protected data.
    normalized_records = [row for row in new_records if str(row.get("text") or "").strip()]
    protected_related: set[str] = set()
    for group in build_grouped_components(normalized_records):
        for row in group:
            if (
                str(row["id"]) in test_guard_ids
                or normalized_text_key(row["text"], strip_word_sep=True) in test_guard_plain_tks
                or str(row.get("upstream_message_id") or "") in test_guard_upstream
                or str(row.get("upstream_id") or "") in test_guard_upstream
                or str(row.get("conversation_id") or "") in test_guard_convs
                or str(row.get("parent_id") or "") in test_guard_ids
                or f"{row.get('source')}:{row.get('parent_id')}" in test_guard_ids
                or (str(row.get("source")), str(row.get("family"))) in test_guard_families
            ):
                protected_related.update(str(item["id"]) for item in group)
                break

    for raw_row in normalized_records:
        row = dict(raw_row)
        txt = str(row.get("text") or "").strip()
        if not txt:
            continue
        rid = str(row["id"])
        tk = str(row.get("text_key") or normalized_text_key(txt))
        ptk = normalized_text_key(txt, strip_word_sep=True)
        row["text_key"] = tk
        parent_key = normalized_text_key(str(row.get("parent_text") or ""), strip_word_sep=True)
        context_key = (ptk, parent_key)
        conv = str(row.get("conversation_id") or "").strip()
        pid = str(row.get("parent_id") or "").strip()
        fam_key = (str(row.get("source") or "active_learning"), str(row["family"])) if row.get("family") else None
        umsg = str(row.get("upstream_message_id") or "").strip()
        uid = str(row.get("upstream_id") or "").strip()

        touches_test = (
            rid in protected_related
            or tk in test_guard_tks
            or ptk in test_guard_plain_tks
            or (uid and uid in test_guard_upstream)
            or (umsg and umsg in test_guard_upstream)
            or (conv and conv in test_guard_convs)
            or (pid and (pid in test_guard_ids or f"{row.get('source')}:{pid}" in test_guard_ids))
            or (fam_key is not None and fam_key in test_guard_families)
        )
        if touches_test:
            blocked_leakage_ids.append(rid)
            continue

        match_loc = None
        for key in (
            f"umsg:{umsg}" if umsg else "",
            f"id:{rid}",
            f"context:{ptk}:{parent_key}",
        ):
            if key and key in existing_lookup:
                match_loc = existing_lookup[key]
                break
        if match_loc is not None:
            sp_name, idx = match_loc
            old_row = existing_by_split[sp_name][idx]
            new_is_gold = str(row.get("label_origin") or "") in gold_origins or row.get("quality_tier") == "gold"
            old_is_silver = str(old_row.get("label_origin") or "") in silver_origins or old_row.get("quality_tier") == "silver"
            same_message = umsg and umsg == str(old_row.get("upstream_message_id") or "")
            if same_message and old_row.get("label_updated_at") != row.get("label_updated_at"):
                existing_by_split[sp_name][idx] = dict(row, split=sp_name)
                accepted_records.append(row)
                upgraded_in_place_ids.append(rid)
            elif new_is_gold and old_is_silver and isinstance(row.get("annotation"), dict):
                if (row.get("text") != old_row.get("text")
                        or row.get("content_version") != old_row.get("content_version")):
                    skipped_duplicate_ids.append(rid)
                    continue
                old_row["annotation"] = row["annotation"]
                for field in ("ironic", "reviewed", "review_votes", "label_updated_at"):
                    if field in row:
                        old_row[field] = row[field]
                old_row["label_origin"] = "human_verified"
                old_row["quality_tier"] = "gold"
                old_row["sample_weight"] = 1.0
                accepted_records.append(row)
                upgraded_in_place_ids.append(rid)
            else:
                skipped_duplicate_ids.append(rid)
            continue

        if rid in seen_new_ids or context_key in seen_new_contexts:
            skipped_duplicate_ids.append(rid)
            continue
        seen_new_ids.add(rid)
        seen_new_contexts.add(context_key)
        candidate_new.append(row)

    added_train: list[dict[str, Any]] = []
    added_val: list[dict[str, Any]] = []
    if candidate_new:
        components = build_grouped_components(candidate_new)
        pinned_train: list[list[dict[str, Any]]] = []
        pinned_val: list[list[dict[str, Any]]] = []
        fresh_components: list[list[dict[str, Any]]] = []

        for grp in components:
            touched_splits: set[str] = set()
            for r in grp:
                plain_key = normalized_text_key(r["text"], strip_word_sep=True)
                touched_splits.update(existing_text_splits.get(plain_key, ()))
                c = str(r.get("conversation_id") or "").strip()
                if c and c in existing_conv_split:
                    touched_splits.add(existing_conv_split[c])
                p = str(r.get("parent_id") or "").strip()
                if p:
                    for cand_p in (p, f"{r.get('source')}:{p}"):
                        if cand_p in existing_id_split:
                            touched_splits.add(existing_id_split[cand_p])
                if r.get("family"):
                    fk = (str(r.get("source")), str(r["family"]))
                    if fk in existing_family_split:
                        touched_splits.add(existing_family_split[fk])
            if len(touched_splits) > 1:
                blocked_leakage_ids.extend(str(r["id"]) for r in grp)
            elif "validation" in touched_splits:
                pinned_val.append(grp)
            elif "train" in touched_splits:
                pinned_train.append(grp)
            else:
                fresh_components.append(grp)

        # Allocate fresh unseen groups into train (1 - val_ratio) and validation (val_ratio), test = 0%
        rng = random.Random(seed)
        val_r = max(0.01, min(0.49, float(val_ratio)))
        alloc_tv: dict[str, list[list[dict[str, Any]]]] = {"train": [], "validation": []}
        if fresh_components:
            # Tiny 1-group batches go to train so small incremental batches always enter training
            if len(fresh_components) == 1:
                alloc_tv["train"].append(fresh_components[0])
            else:
                # Reuse multi-label deficit allocator across train/validation only
                total_rows = sum(len(g) for g in fresh_components)
                target = {"train": total_rows * (1.0 - val_r), "validation": total_rows * val_r}
                label_totals: Counter[str] = Counter()
                g_infos: list[tuple[list[dict[str, Any]], Counter[str], int]] = []
                for g in fresh_components:
                    c_tags: Counter[str] = Counter()
                    for r in g:
                        for tag in set(_row_stratify_tags(r)):
                            c_tags[tag] += 1
                    label_totals.update(c_tags)
                    g_infos.append((g, c_tags, len(g)))
                order = list(range(len(g_infos)))
                rng.shuffle(order)
                tie_rank = {i: pos for pos, i in enumerate(order)}
                ordered = sorted(
                    range(len(g_infos)),
                    key=lambda i: (-(min((label_totals[t] for t in g_infos[i][1]), default=total_rows) - g_infos[i][2] * 2.0), tie_rank[i]),
                )
                sp_rows = {"train": 0, "validation": 0}
                sp_labels = {"train": Counter(), "validation": Counter()}
                for idx in ordered:
                    g, g_tags, g_len = g_infos[idx]
                    best_sp = "train"
                    best_sc = -1e18
                    for sp_name, ratio in (("train", 1.0 - val_r), ("validation", val_r)):
                        r_def = (target[sp_name] - sp_rows[sp_name]) / max(target[sp_name], 1.0)
                        l_def = 0.0
                        for tag, cnt in g_tags.items():
                            desire = max(label_totals[tag] * ratio, 0.25)
                            l_def += (desire - sp_labels[sp_name][tag]) / desire * cnt
                        sc = l_def * 2.0 + r_def + rng.random() * 1e-6
                        if sc > best_sc:
                            best_sc = sc
                            best_sp = sp_name
                    alloc_tv[best_sp].append(g)
                    sp_rows[best_sp] += g_len
                    sp_labels[best_sp].update(g_tags)

        for grp in pinned_train + alloc_tv["train"]:
            added_train.extend(dict(r, split="train") for r in grp)
        for grp in pinned_val + alloc_tv["validation"]:
            added_val.extend(dict(r, split="validation") for r in grp)

    splits: dict[str, list[dict[str, Any]]] = {
        "train": base_train + added_train,
        "validation": base_val + added_val,
        "test": frozen_test,
    }
    integrity = verify_split_integrity(splits, contrast_path=contrast_path)
    manifest = {
        "split_version": "synapse_incremental_frozen_test_v3",
        "frozen_splits_dir": str(frozen_dir),
        "seed": seed,
        "val_ratio": val_ratio,
        "accepted_active_records": [
            {key: row.get(key) for key in (
                "id", "upstream_message_id", "content_version", "label_updated_at", "consumed_by_run_id", "quality_tier"
            )}
            for row in [*accepted_records, *added_train, *added_val]
            if row.get("upstream_message_id")
        ],
        "added_counts": {"train": len(added_train), "validation": len(added_val), "test": 0},
        "upgraded_in_place_count": len(upgraded_in_place_ids),
        "blocked_leakage_count": len(blocked_leakage_ids),
        "blocked_leakage_ids": blocked_leakage_ids[:50],
        "skipped_duplicate_count": len(skipped_duplicate_ids),
        "integrity": integrity,
        "splits": {name: summarize_split_labels(splits[name]) for name in SPLIT_NAMES},
        "ids_by_split": {name: [str(r["id"]) for r in splits[name]] for name in SPLIT_NAMES},
    }
    return splits, manifest


def evaluate_rule_baseline(splits: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Measure current rule baseline (classify_review) separately per split on ViMovieABSA & Synapse."""
    report: dict[str, Any] = {"classifier": "review_rules_v1", "splits": {}}
    for name in SPLIT_NAMES:
        rows = splits[name]
        vm_counts: Counter[str] = Counter()
        syn_intent_counts: Counter[str] = Counter()
        syn_praise_counts: Counter[str] = Counter()

        for row in rows:
            guess = classify_review(row["text"])
            pred_praise = guess["sentiment"] in {"positive", "mixed"}
            pred_q = "question" in guess["intents"]

            if isinstance(row.get("aspect_labels"), dict):
                vals = [row["aspect_labels"].get(a) for a in FILM_ASPECTS]
                if any(v is None for v in vals):
                    vm_counts["skipped"] += 1
                    continue
                actual_praise = "positive" in vals
                vm_counts[{
                    (True, True): "tp", (True, False): "fn",
                    (False, True): "fp", (False, False): "tn",
                }[actual_praise, pred_praise]] += 1
            elif isinstance(row.get("annotation"), dict):
                ann = row["annotation"]
                if ann.get("status") != "labeled":
                    syn_praise_counts["uncertain_rows"] += 1
                    continue
                actual_film_praise = any(
                    op.get("aspect") in FILM_ASPECTS and op.get("sentiment") == "positive"
                    for op in ann.get("opinions") or []
                )
                actual_q = bool(set(ann.get("intents") or []) & {"question", "schedule_question"})
                syn_praise_counts[{
                    (True, True): "tp", (True, False): "fn",
                    (False, True): "fp", (False, False): "tn",
                }[actual_film_praise, pred_praise]] += 1
                syn_intent_counts[{
                    (True, True): "tp", (True, False): "fn",
                    (False, True): "fp", (False, False): "tn",
                }[actual_q, pred_q]] += 1

        def prf(c: Counter[str]) -> dict[str, Any]:
            tp, fp, fn = c["tp"], c["fp"], c["fn"]
            p = tp / max(1, tp + fp)
            r = tp / max(1, tp + fn)
            f1 = 2 * tp / max(1, 2 * tp + fp + fn)
            return {"counts": dict(c), "precision": round(p, 4), "recall": round(r, 4), "f1": round(f1, 4)}

        report["splits"][name] = {
            "total": len(rows),
            "vimovieabsa_any_film_praise": prf(vm_counts),
            "synapse_any_film_praise": prf(syn_praise_counts),
            "synapse_question_intent": prf(syn_intent_counts),
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=Path("tmp/sentiment-pilot/corpus-v1.jsonl"))
    parser.add_argument("--contrasts", type=Path, default=Path("data/eval/sentiment_contrasts.csv"))
    parser.add_argument("--out-dir", type=Path, default=Path("tmp/sentiment-pilot/splits"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--ratios", type=float, nargs=3, default=(0.8, 0.1, 0.1))
    parser.add_argument("--synapse-ratios", type=float, nargs=3, default=(0.6, 0.2, 0.2))
    parser.add_argument("--preserve-splits-dir", type=Path, default=None)
    parser.add_argument("--freeze-from-dir", type=Path, default=None)
    parser.add_argument("--new-records", type=Path, default=None)
    parser.add_argument("--gold-eval", type=Path, default=None)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    args = parser.parse_args()

    if args.freeze_from_dir is not None:
        extra_rows = read_rows(args.new_records) if args.new_records and args.new_records.exists() else []
        splits, manifest = build_incremental_splits(
            args.freeze_from_dir,
            extra_rows,
            seed=args.seed,
            val_ratio=args.val_ratio,
            contrast_path=args.contrasts,
            gold_eval_path=args.gold_eval,
        )
    else:
        corpus_bytes = args.corpus.read_bytes()
        corpus_sha = hashlib.sha256(corpus_bytes).hexdigest()
        records = read_rows(args.corpus)
        splits, manifest = split_corpus(
            records,
            seed=args.seed,
            ratios=tuple(args.ratios),
            synapse_ratios=tuple(args.synapse_ratios),
            contrast_path=args.contrasts,
            corpus_sha256=corpus_sha,
            preserve_splits_dir=args.preserve_splits_dir,
        )
    baseline_report = evaluate_rule_baseline(splits)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name in SPLIT_NAMES:
        write_rows(args.out_dir / f"{name}.jsonl", splits[name])
    (args.out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (args.out_dir / "baseline-splits.json").write_text(
        json.dumps(baseline_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "out_dir": str(args.out_dir),
        "total_records": manifest["total_records"],
        "total_groups": manifest["total_groups"],
        "integrity": manifest["integrity"],
        "split_sizes": {k: v["total_records"] for k, v in manifest["splits"].items()},
        "baseline": baseline_report["splits"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
