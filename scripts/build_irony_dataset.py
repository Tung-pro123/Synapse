"""Run from repo root with python -m scripts.build_irony_dataset."""
import csv
import json
import random
from pathlib import Path

from services.streaming.sentiment_pilot import canonical

DATA = Path(__file__).resolve().parents[1] / "data/sentiment"
OUT = DATA / "irony_v1"


def opinion(text, evidence, aspect, sentiment):
    start = text.index(evidence)
    return dict(aspect=aspect, sentiment=sentiment, evidence=evidence,
                start=start, end=start + len(evidence))


def generate():
    groups = (DATA / "irony_pairs_v1.txt").read_text(encoding="utf8").strip().lstrip("#").split("\n#")
    for g, group in enumerate(groups):
        header, *lines = group.splitlines()
        aspect, kind, *starts = header.split("|")
        extra = ("Nhạc phim rất cuốn", "music") if aspect != "music" else ("Diễn xuất rất tốt", "acting")
        other = ("App cứ đứng hình", "playback") if aspect != "playback" else ("Kịch bản quá rối", "plot")
        for n, line in enumerate(lines):
            # Rotate held-out pairs by theme. Keep the original reported failure in test.
            slot = (n + 3 * g) % 10
            split = "test" if slot in (0, 5) else "dev" if slot == 3 else "train"
            family = f"irony1-{kind}-{n:02}"
            for j, opening in enumerate(starts):
                for side, cue in enumerate(line.split("|")):
                    ironic = side == 0
                    polarity = "negative" if ironic else "positive"
                    if kind == "reverse":
                        polarity = "positive" if ironic else "negative"
                    if kind == "understatement" and not ironic:
                        polarity = "neutral"
                    core = opening + ", " + cue
                    variants = [
                        opening + " " + cue, "Theo mình thì " + opening.lower() + ", " + cue,
                        "Báo cáo cả nhà: " + opening.upper() + "... " + cue + " 🙃",
                        "Tui nói thiệt nha, " + opening.lower() + ", " + cue + " :))",
                        "Vừa xem cùng cả nhà. " + core + ".",
                        core + ". Có ai thấy giống mình không?",
                        core + ". Tập sau khi nào ra vậy?",
                        extra[0] + ". " + core + ".",
                        other[0] + ". " + core + ".",
                        "review nhanh nè\n" + opening.lower() + " — " + cue + " 🥲",
                    ]
                    for v, text in enumerate(variants):
                        start = text.casefold().index(opening.casefold())
                        end = text.index(cue) + len(cue)
                        ops = [opinion(text, text[start:end], aspect, polarity)]
                        intents = ["opinion"]
                        if v in (5, 6):
                            intents.append("question" if v == 5 else "schedule_question")
                        if v in (7, 8):
                            evidence, target = extra if v == 7 else other
                            ops.append(opinion(text, evidence, target, "positive" if v == 7 else "negative"))
                        pair = f"{family}-{j}-{v}"
                        yield dict(id=f"{pair}-{side}", family=family, pair_id=pair, split=split,
                                   text=text, parent_text="", ironic=ironic, cue=cue, theme=kind,
                                   target_aspect=aspect, target_sentiment=polarity,
                                   label_origin="synthetic_irony_v1", reviewed=False,
                                   annotation=canonical(dict(status="labeled", intents=intents, opinions=ops), text))


def main():
    rows = list(generate())
    rng = random.Random(20261217)
    rng.shuffle(rows)
    OUT.mkdir(exist_ok=True)
    for split in ("train", "dev", "test"):
        part = [r for r in rows if r["split"] == split]
        with (OUT / f"{split}.jsonl").open("w", encoding="utf8") as f:
            for r in part:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(split, len(part))
    with (OUT / "preview.csv").open("w", encoding="utf-8-sig", newline="") as f:
        fields = ["id", "split", "text", "ironic", "target_aspect", "target_sentiment", "theme", "reviewed"]
        writer = csv.DictWriter(f, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
