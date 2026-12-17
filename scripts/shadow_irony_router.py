"""Compare offline routing policies with optional teacher snapshots."""
import argparse
from pathlib import Path

from scripts.audit_irony_dataset import read, write_json
from services.streaming.irony_policy import irony_requires_review


def shadow(rows, snapshots, *, mode, budget=0, selective_tau=.65, irony_tau=.8):
    if mode not in {"off", "current", "selective", "irony"} or budget < 0:
        raise ValueError("Invalid routing mode or request budget")
    outcomes = {}
    requested = simulated = cached = 0
    for row in rows:
        rid = row["id"]
        if rid in outcomes:
            raise ValueError(f"{rid}: duplicate prediction")
        uncertain = row["status"] == "uncertain"
        probability = row.get("irony_probability")
        route = (
            mode == "current" and bool(row.get("would_route"))
            or mode in {"selective", "irony"} and (uncertain or row["confidence"] < selective_tau)
            or mode == "irony" and (bool(row.get("clause_conflicts")) or
                                     irony_requires_review(probability, irony_tau))
        )
        outcomes[rid] = "uncertain" if uncertain else "local"
        if not route:
            continue
        requested += 1
        outcomes[rid] = "uncertain"
        snapshot = snapshots.get(rid)
        if not snapshot:
            continue
        if snapshot.get("cached"):
            cached += 1
        elif simulated >= budget:
            continue
        else:
            simulated += 1
        if snapshot["status"] == "labeled":
            outcomes[rid] = "teacher"
    return dict(rows=len(outcomes), requested=requested, snapshot_calls=simulated, cached=cached, outcomes=outcomes,
                uncertain=sum(v == "uncertain" for v in outcomes.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--snapshots", type=Path)
    parser.add_argument("--budget", type=int, default=0)
    parser.add_argument("--selective-tau", type=float, default=.65)
    parser.add_argument("--irony-tau", type=float, default=.8)
    args = parser.parse_args()
    rows = read(args.input)
    snapshots = {r["id"]: r for r in read(args.snapshots)} if args.snapshots else {}
    modes = ["off", "selective", "irony"]
    if all("would_route" in r for r in rows):
        modes.append("current")
    write_json(args.output, {mode: shadow(rows, snapshots, mode=mode, budget=args.budget,
                                          selective_tau=args.selective_tau, irony_tau=args.irony_tau)
                             for mode in modes})


if __name__ == "__main__":
    main()
