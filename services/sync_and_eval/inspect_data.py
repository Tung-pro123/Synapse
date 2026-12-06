"""Profile a contest input or labeled sample before choosing a model."""

import argparse
import json
from collections import Counter

from services.streaming.data_io import read_rows


def profile(rows, text_field, label_field, id_field):
    fields = sorted({key for row in rows for key in row if key is not None})
    for field in (text_field, label_field, id_field):
        if field and field not in fields:
            raise ValueError(f"Unknown column {field!r}. Available columns: {fields}")
    report = {"rows": len(rows), "columns": fields}
    if text_field:
        texts = [row.get(text_field) for row in rows]
        lengths = sorted(len(text.strip()) for text in texts if isinstance(text, str) and text.strip())
        report["missing_or_invalid_text"] = len(rows) - len(lengths)
        report["longest_text_chars"] = max(lengths, default=0)
    if label_field:
        labels = [row.get(label_field) for row in rows]
        report["missing_labels"] = sum(label is None or label == "" for label in labels)
        report["label_counts"] = dict(Counter(
            json.dumps(label, ensure_ascii=False, sort_keys=True) if isinstance(label, (dict, list))
            else str(label) for label in labels if label is not None and label != ""
        ))
    if id_field:
        ids = [str(row[id_field]).strip() for row in rows if row.get(id_field) is not None]
        counts = Counter(value for value in ids if value)
        report["missing_ids"] = len(rows) - sum(counts.values())
        report["repeated_id_rows"] = sum(count - 1 for count in counts.values())
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    parser.add_argument("--text-field")
    parser.add_argument("--label-field")
    parser.add_argument("--id-field")
    args = parser.parse_args()
    print(json.dumps(profile(read_rows(args.file), args.text_field, args.label_field, args.id_field),
                     ensure_ascii=True, indent=2))
