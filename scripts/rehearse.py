"""Run the team's offline rehearsal from any working directory."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp


ROOT = Path(__file__).resolve().parents[1]


def run(*arguments):
    result = subprocess.run(
        [sys.executable, "-m", "services.streaming", *map(str, arguments)],
        cwd=ROOT, check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def main():
    base = ROOT / "tmp"
    base.mkdir(exist_ok=True)
    folder = Path(mkdtemp(prefix="rehearsal-", dir=base))
    inputs, outputs, errors = [folder / name for name in ("input.jsonl", "output.jsonl", "errors.jsonl")]
    run("simulate", "--output", inputs)
    run("batch", inputs, "--run-id", "rehearsal", "--db", folder / "results.sqlite3",
        "--output", outputs, "--failures-output", errors, "--retry-delay", "0")
    score = run("eval", outputs, ROOT / "data/samples/demo-labels.jsonl")
    success, failures = rows(outputs), rows(errors)
    expected_ids = sorted(item["message_id"] for item in rows(inputs))
    actual_ids = sorted(item["message_id"] for item in success + failures)
    if actual_ids != expected_ids or len(expected_ids) != 6:
        raise RuntimeError("Input and result IDs do not match the six rehearsal cases")
    if score["correct"] != 5 or len(success) != 5 or len(failures) != 1:
        raise RuntimeError(f"Unexpected rehearsal outcome: {score}")
    print(f"PASS | 6 IDs accounted for | 5 correct actions | 1 simulated failure\n{folder}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.stderr or str(error))
