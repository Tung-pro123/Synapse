"""Project predictions onto submission columns, following the input ID order."""

import argparse
from pathlib import Path

from services.streaming.data_io import read_rows, write_rows


def index_rows(rows, field):
    indexed = {}
    for row in rows:
        value = row.get(field)
        if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).strip():
            raise ValueError(f"Missing or invalid {field}")
        key = str(value)
        if key in indexed:
            raise ValueError(f"Duplicate {field}: {key!r}")
        indexed[key] = row
    return indexed


def project(inputs, predictions, input_id, prediction_id, columns):
    expected = index_rows(inputs, input_id)
    actual = index_rows(predictions, prediction_id)
    missing = expected.keys() - actual.keys()
    extra = actual.keys() - expected.keys()
    if missing or extra:
        raise ValueError(f"ID mismatch: missing={len(missing)} {sorted(missing)[:3]}, extra={len(extra)} {sorted(extra)[:3]}")
    fields = {}
    for column in columns:
        target, sep, source = column.partition("=")
        if not sep or not target or not source or target in fields:
            raise ValueError(f"Invalid or duplicate column: {column}")
        fields[target] = source
    result = []
    for key, original in expected.items():
        row = {}
        for target, source in fields.items():
            if source == prediction_id:
                row[target] = original[input_id]
            elif source in actual[key]:
                row[target] = actual[key][source]
            else:
                raise ValueError(f"ID {key!r}: missing prediction field {source!r}")
        result.append(row)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--input-id", default="message_id")
    parser.add_argument("--prediction-id", default="message_id")
    parser.add_argument("--column", action="append", required=True, metavar="TARGET=SOURCE")
    args = parser.parse_args()
    if args.output.resolve() in {args.inputs.resolve(), args.predictions.resolve()}:
        parser.error("Choose a separate output file")
    try:
        rows = project(read_rows(args.inputs), read_rows(args.predictions),
                       args.input_id, args.prediction_id, args.column)
        if not rows:
            raise ValueError("Empty input dataset")
        write_rows(args.output, rows)
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Exported {len(rows)} rows")
