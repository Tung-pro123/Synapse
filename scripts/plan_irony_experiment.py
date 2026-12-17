"""Create a dry-run manifest for the V2/V3 experiment."""
import argparse
from collections import Counter, defaultdict
import hashlib
import math
from pathlib import Path
import random

from scripts.audit_irony_dataset import read, write_json


def select_train(rows, *, seed, family_limit=4, weak_weight=None):
    if family_limit < 1 or (weak_weight is not None and not 0.05 <= weak_weight <= 0.35):
        raise ValueError("Invalid family cap or weak-label weight")
    groups, ids = defaultdict(list), set()
    for row in rows:
        rid = row["id"]
        if row["split"] != "train" or rid in ids:
            raise ValueError(f"{rid}: training partition or unique ID required")
        ids.add(rid)
        reviewed = row.get("reviewed") is True and row["label_origin"] in {"human_agreed", "human_verified"}
        if not reviewed and (weak_weight is None or row["label_origin"] != "synthetic_irony_v1"):
            if row.get("reviewed") is True:
                raise ValueError(f"{rid}: invalid review provenance")
            continue
        label = row.get("ironic")
        if label is not None and type(label) is not bool:
            raise ValueError(f"{rid}: expected boolean or null irony label")
        groups[row["family"]].append(dict(id=rid, family=row["family"], origin=row["label_origin"],
                                          sample_weight=1.0 if reviewed else weak_weight, ironic=label))
    rng = random.Random(seed)
    selected = []
    for _, group in sorted(groups.items()):
        selected.extend(rng.sample(sorted(group, key=lambda row: row["id"]), min(len(group), family_limit)))
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--weak-weight", type=float)
    parser.add_argument("--irony-loss-weight", type=float, default=0.0)
    args = parser.parse_args()
    if not math.isfinite(args.irony_loss_weight) or args.irony_loss_weight < 0:
        parser.error("Irony loss weight must be finite and nonnegative")
    if hashlib.sha256(args.train.read_bytes()).hexdigest() != args.sha256.lower():
        parser.error("Training data hash mismatch")
    selected = select_train(read(args.train), seed=args.seed, weak_weight=args.weak_weight)
    args.output_dir.mkdir(parents=True, exist_ok=False)
    write_json(args.output_dir / "dry_run.json",
               dict(seed=args.seed, train_sha256=args.sha256, rows=selected,
                    origins=Counter(row["origin"] for row in selected), family_limit=4,
                    irony_loss_weight=args.irony_loss_weight,
                    valid_irony_labels=sum(type(row["ironic"]) is bool for row in selected),
                    runs={"A": "V2_baseline", "B": "V2_finetune", "C": "V3_finetune_with_irony"}))


if __name__ == "__main__":
    main()
