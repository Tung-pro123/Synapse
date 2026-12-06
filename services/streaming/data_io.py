import csv
import json
from pathlib import Path
from tempfile import NamedTemporaryFile


def read_rows(path):
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as source:
        if path.suffix.lower() == ".csv":
            rows = list(csv.DictReader(source))
        elif path.suffix.lower() == ".jsonl":
            rows = [json.loads(line) for line in source if line.strip()]
        elif path.suffix.lower() == ".json":
            rows = json.load(source)
        else:
            raise ValueError(f"{path}: expected CSV, JSON or JSONL")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"{path}: expected a list of objects")
    return rows


def write_rows(path, rows):
    path = Path(path)
    rows = list(rows)
    suffix = path.suffix.lower()
    if suffix not in {".csv", ".json", ".jsonl"}:
        raise ValueError(f"{path}: expected CSV, JSON or JSONL")
    path.parent.mkdir(parents=True, exist_ok=True)
    target = NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent,
        prefix=f".{path.name}.", suffix=".tmp", delete=False,
    )
    temporary = Path(target.name)
    try:
        with target:
            if suffix == ".csv":
                fields = list(dict.fromkeys(key for row in rows for key in row))
                writer = csv.DictWriter(target, fieldnames=fields)
                if fields:
                    writer.writeheader()
                for row in rows:
                    writer.writerow({
                        key: json.dumps(value, ensure_ascii=False)
                        if isinstance(value, (dict, list, bool)) else value
                        for key, value in row.items()
                    })
            elif suffix == ".json":
                json.dump(rows, target, ensure_ascii=False, indent=2)
                target.write("\n")
            else:
                for row in rows:
                    target.write(json.dumps(row, ensure_ascii=False) + "\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load_messages(path, fields, context_fields, namespace):
    mapping = {field: field for field in (
        "message_id", "conversation_id", "user_id", "channel", "text", "timestamp", "metadata"
    )}
    for expression in fields:
        field, _, source = expression.partition("=")
        if field not in mapping or not source:
            raise ValueError(f"Invalid field mapping: {expression!r} (use internal=source)")
        mapping[field] = source

    messages = []
    seen = set()
    for index, row in enumerate(read_rows(path), start=1):
        message = {name: row.get(column) for name, column in mapping.items()}
        if not isinstance(message["text"], str) or not message["text"].strip():
            raise ValueError(f"{path}: item {index} has no text in {mapping['text']!r}")
        for name in ("message_id", "conversation_id"):
            value = message[name]
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (str, int))
            ):
                raise ValueError(f"{path}: item {index} has an invalid {mapping[name]!r}")
            message[name] = "" if value is None else str(value).strip()
        message["message_id"] = message["message_id"] or f"{namespace}:{index}"
        message["conversation_id"] = message["conversation_id"] or message["message_id"]
        if message["message_id"] in seen:
            raise ValueError(f"{path}: duplicate message_id {message['message_id']!r}")
        seen.add(message["message_id"])
        metadata = message["metadata"]
        if isinstance(metadata, str) and metadata.strip():
            metadata = json.loads(metadata)
        if metadata is None or metadata == "":
            metadata = {}
        if not isinstance(metadata, dict):
            raise ValueError(f"{path}: item {index} metadata must be an object")
        context = {name: row[name] for name in context_fields if name in row}
        message["metadata"] = {**metadata, **context}
        messages.append(message)
    return messages
