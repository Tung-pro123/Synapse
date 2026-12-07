import argparse
import json
import math
import os
from contextlib import closing
from pathlib import Path

from services.sync_and_eval.dataset import evaluate, simulate

from .data_io import load_messages, read_rows, write_rows
from .pipeline import RateLimiter, http_handler, load_handler, process_batch, process_message
from .store import ResultStore


def load_local_env():
    path = Path(".env")
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            key = key.strip()
            if separator and key.isidentifier():
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                    value = value[1:-1]
                os.environ.setdefault(key, value)


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected an integer greater than zero")
    return number


def nonnegative_int(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("expected an integer of zero or more")
    return number


def nonnegative_seconds(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("expected a finite number of zero or more")
    return number


def add_input_flags(parser):
    parser.add_argument("input", type=Path)
    parser.add_argument("--field", action="append", default=[], metavar="INTERNAL=SOURCE")
    parser.add_argument("--context-field", action="append", default=[], metavar="SOURCE")
    parser.add_argument("--namespace", help="Prefix for generated message IDs (default: input filename)")


def add_kafka_flags(parser):
    parser.add_argument("--bootstrap", default=os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"))
    parser.add_argument("--partitions", type=positive_int, default=6, help="Partitions for new topics")


def add_store_flags(parser):
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--db", default="tmp/synapse.sqlite3")


def add_ai_flags(parser):
    connection = parser.add_mutually_exclusive_group()
    connection.add_argument("--handler", help="Python module:function accepting a message dict")
    connection.add_argument("--ai-url", help="Endpoint that accepts a JSON POST and returns a JSON object")
    parser.add_argument("--workers", type=positive_int, default=os.getenv("MAX_CONCURRENT_AI_WORKERS", "5"))
    parser.add_argument("--retries", type=nonnegative_int, default=os.getenv("MAX_RETRIES", "3"))
    parser.add_argument("--retry-delay", type=nonnegative_seconds, default=0.25, help="Initial backoff in seconds")
    parser.add_argument("--requests-per-second", type=nonnegative_seconds, default=0, help="0 disables rate limiting")
    parser.add_argument("--http-timeout", type=positive_int, default=25)


def parse_args():
    parser = argparse.ArgumentParser(description="Run the Synapse message pipeline")
    commands = parser.add_subparsers(dest="command", required=True)

    reviews = commands.add_parser("tmdb-reviews", help="Fetch a snapshot of TMDB movie reviews")
    reviews.add_argument("movie_id", type=positive_int)
    reviews.add_argument("--language", default="en-US")
    reviews.add_argument("--max-pages", type=positive_int, default=1)
    reviews.add_argument("--output", required=True)
    reviews.add_argument("--save-to-dashboard", action="store_true", help="Upsert reviews into the dashboard SQLite database")

    simulation = commands.add_parser("simulate", help="Generate synthetic messages")
    simulation.add_argument("--count", type=positive_int, default=6)
    simulation.add_argument("--namespace", default="demo")
    simulation.add_argument("--output", required=True)

    batch = commands.add_parser("batch", help="Process a file locally")
    add_input_flags(batch)
    add_store_flags(batch)
    add_ai_flags(batch)
    batch.add_argument("--output", required=True)
    batch.add_argument("--failures-output")

    producer = commands.add_parser("publish", help="Send a file of messages to Kafka")
    add_input_flags(producer)
    add_kafka_flags(producer)

    worker = commands.add_parser("worker", help="Process Kafka messages")
    add_kafka_flags(worker)
    add_store_flags(worker)
    add_ai_flags(worker)
    worker.add_argument("--idle-seconds", type=nonnegative_seconds, default=0)

    export = commands.add_parser("export", help="Export stored results")
    add_store_flags(export)
    export.add_argument("--output", required=True)
    export.add_argument("--failures", action="store_true")

    evaluation = commands.add_parser("eval", help="Compare action predictions with reference labels")
    evaluation.add_argument("predictions")
    evaluation.add_argument("labels")
    evaluation.add_argument("--id-field", default="message_id")
    evaluation.add_argument("--label-field", default="action")
    return parser, parser.parse_args()


def topic_names():
    return {
        "raw": os.getenv("KAFKA_TOPIC_RAW_INPUTS", "raw-inputs"),
        "responses": os.getenv("KAFKA_TOPIC_AI_RESPONSES", "ai-responses"),
        "escalations": os.getenv("KAFKA_TOPIC_ESCALATIONS", "escalations"),
        "retry": os.getenv("KAFKA_TOPIC_RETRY", "ai-retry"),
        "dlq": os.getenv("KAFKA_TOPIC_DLQ", "ai-dlq"),
    }


def read_input(args):
    return load_messages(args.input, args.field, args.context_field, args.namespace or args.input.stem)


def processor(args, store):
    handler = http_handler(args.ai_url, args.http_timeout) if args.ai_url else load_handler(args.handler)
    limiter = RateLimiter(args.requests_per_second)

    def process(message, on_retry):
        previous = store.get(args.run_id, message["message_id"])
        if previous is not None:
            return previous
        route, output = process_message(
            message, handler, limiter, args.retries, args.retry_delay, on_retry
        )
        return store.save(args.run_id, route, output)

    return process


def run(args):
    if args.command == "tmdb-reviews":
        from .tmdb import movie_reviews

        rows = movie_reviews(args.movie_id, args.language, args.max_pages, os.getenv("TMDB_READ_ACCESS_TOKEN"))
        write_rows(args.output, rows)
        result = {"reviews": len(rows), "output": args.output}
        if args.save_to_dashboard:
            from services.sync_and_eval.db import DB_PATH
            from .review_store import save_reviews

            result["changed"] = save_reviews(DB_PATH, rows)
        return result
    if args.command == "simulate":
        write_rows(args.output, simulate(args.count, args.namespace))
        return {"generated": args.count, "output": args.output}
    if args.command == "eval":
        return evaluate(read_rows(args.predictions), read_rows(args.labels), args.id_field, args.label_field)
    if args.command in ("publish", "worker"):
        from . import kafka

        topics = topic_names()
        if len(set(topics.values())) != len(topics):
            raise ValueError("Configure a distinct Kafka topic for each route")
        kafka.ensure_topics(args.bootstrap, topics, args.partitions)
        if args.command == "publish":
            messages = read_input(args)
            kafka.publish(kafka.make_producer(args.bootstrap), topics["raw"], messages)
            return {"published": len(messages), "topic": topics["raw"]}

    with closing(ResultStore(args.db)) as store:
        if args.command == "export":
            rows = store.export(args.run_id, args.failures)
            write_rows(args.output, rows)
            return {"exported": len(rows), "output": args.output, "run_id": args.run_id}

        process = processor(args, store)
        if args.command == "worker":
            print(f"Listening on {topics['raw']} with {args.workers} workers.", flush=True)
            kafka.run_workers(args.bootstrap, topics, args.workers, args.run_id, args.idle_seconds, store, process)
        else:
            def process_local(message):
                return process(message, lambda event: None)

            results = process_batch(read_input(args), args.workers, process_local)
            write_rows(args.output, (payload for route, payload in results if route != "dlq"))
            if args.failures_output:
                write_rows(args.failures_output, (payload for route, payload in results if route == "dlq"))
        return {"run_id": args.run_id, "counts": store.counts(args.run_id)}


def main():
    load_local_env()
    parser, args = parse_args()
    try:
        result = run(args)
    except (ValueError, KeyError, ImportError, AttributeError, OSError) as error:
        parser.exit(1, f"{type(error).__name__}: {error}\n")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
