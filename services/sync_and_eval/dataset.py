from collections import Counter


DEMO_MESSAGES = (
    ("Shop còn hàng không ạ?", None),
    ("Shop giao thiếu 1 cái áo ròi, ko rep ib à 😡", None),
    ("Spam quảng cáo", None),
    ("Cho hỏi giờ mở cửa ạ", "retry"),
    ("Mình cần hỗ trợ đơn hàng", "dead_letter"),
    ("Mình muốn khiếu nại đơn hàng", None),
)


def simulate(count, namespace):
    for index in range(count):
        text, case = DEMO_MESSAGES[index % len(DEMO_MESSAGES)]
        yield {
            "message_id": f"{namespace}:{index + 1}",
            "conversation_id": f"{namespace}:{index // 2 + 1}",
            "channel": "demo",
            "text": text,
            "metadata": {"demo_case": case} if case else {},
        }


def evaluate(predictions, labels, id_field, label_field):
    indexed = {}
    for row in predictions:
        key = str(row["message_id"])
        if key in indexed:
            raise ValueError(f"Duplicate prediction for {key!r}")
        indexed[key] = row["action"]

    gold_ids = set()
    correct = 0
    missing = 0
    confusion = Counter()
    for row in labels:
        key = str(row[id_field])
        if key in gold_ids:
            raise ValueError(f"Duplicate label for {key!r}")
        gold_ids.add(key)
        expected = row[label_field]
        predicted = indexed.get(key)
        if not isinstance(expected, str) or not expected.strip():
            raise ValueError(f"Missing reference label for {key!r}")
        if predicted == expected:
            correct += 1
        if predicted is None:
            missing += 1
        confusion[expected, predicted] += 1
    if not gold_ids:
        raise ValueError("No reference labels")
    support = Counter()
    predicted_totals = Counter()
    for (expected, predicted), count in confusion.items():
        support[expected] += count
        if predicted is not None:
            predicted_totals[predicted] += count
    per_class = []
    for label in dict.fromkeys([*support, *predicted_totals]):
        hits = confusion[label, label]
        actual = support[label]
        assigned = predicted_totals[label]
        per_class.append({
            "label": label,
            "support": actual,
            "precision": hits / assigned if assigned else 0.0,
            "recall": hits / actual if actual else 0.0,
            "f1": 2 * hits / (actual + assigned),
        })
    return {
        "labeled": len(gold_ids),
        "correct": correct,
        "missing": missing,
        "unlabeled_predictions": len(indexed.keys() - gold_ids),
        "accuracy": correct / len(gold_ids),
        "macro_f1": sum(item["f1"] for item in per_class) / len(per_class),
        "per_class": per_class,
        "confusion": [
            {"expected": expected, "predicted": predicted, "count": count}
            for (expected, predicted), count in confusion.items()
        ],
    }
