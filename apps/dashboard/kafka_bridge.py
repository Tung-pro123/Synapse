"""Durable handoff from the Track 2 archive to Redpanda and the AI engine."""

import json
import sqlite3
import threading
import uuid
from contextlib import closing

from confluent_kafka import Consumer, KafkaException

from services.streaming.kafka import ensure_topics, make_producer, publish


class TrackKafkaBridge:
    def __init__(self, receiver, bootstrap, topic):
        self.receiver = receiver
        self.database = receiver.database
        self.bootstrap = bootstrap
        self.topic = topic
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.errors = {"producer": "", "consumer": ""}
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS track_kafka_outbox (
                    event_row_id INTEGER PRIMARY KEY REFERENCES track_events(id),
                    published INTEGER NOT NULL DEFAULT 0
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS track_kafka_pending
                ON track_kafka_outbox(event_row_id) WHERE published = 0
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS track_kafka_state (
                    id INTEGER PRIMARY KEY, archive_id TEXT NOT NULL, topic TEXT NOT NULL
                )
            """)
            db.execute("INSERT OR IGNORE INTO track_kafka_state VALUES (1, ?, ?)", (uuid.uuid4().hex, topic))
            self.archive_id, saved_topic = db.execute(
                "SELECT archive_id, topic FROM track_kafka_state WHERE id = 1"
            ).fetchone()
            if saved_topic != topic:
                raise ValueError(f"Database already uses Kafka topic {saved_topic!r}. Choose a new --db to change topic.")
        self.group = f"synapse.track2.{self.archive_id}"
        ensure_topics(bootstrap, {"input": topic}, partitions=6)
        for target in (self._produce, self._consume):
            threading.Thread(target=target, daemon=True).start()

    def snapshot(self):
        with closing(sqlite3.connect(self.database, timeout=5)) as db:
            pending, published, processed = db.execute("""
                SELECT COUNT(NULLIF(o.published, 1)),
                       COUNT(NULLIF(o.published, 0)),
                       COUNT(a.event_row_id)
                FROM track_kafka_outbox o
                LEFT JOIN ai_results a ON a.event_row_id = o.event_row_id
            """).fetchone()
        with self.lock:
            errors = dict(self.errors)
        return {
            "mode": "kafka", "topic": self.topic, "group": self.group,
            "pending_publish": pending, "published": published, "processed": processed,
            "errors": errors,
        }

    def _error(self, stage, error=None):
        with self.lock:
            self.errors[stage] = type(error).__name__ if error else ""

    def _produce(self):
        producer = make_producer(self.bootstrap)
        while not self.stop.is_set():
            try:
                with closing(sqlite3.connect(self.database, timeout=5)) as db:
                    rows = db.execute("""
                        SELECT t.id, t.envelope
                        FROM track_kafka_outbox o JOIN track_events t ON t.id = o.event_row_id
                        WHERE o.published = 0 ORDER BY o.event_row_id LIMIT 30
                    """).fetchall()
                    if rows:
                        messages = []
                        for row_id, raw in rows:
                            envelope = json.loads(raw)
                            payload = envelope.get("payload")
                            payload = payload if isinstance(payload, dict) else {}
                            key = payload.get("conversation_id") or payload.get("parent_message_id")
                            key = key or payload.get("message_id") or envelope.get("event_id") or row_id
                            messages.append({"archive_id": self.archive_id, "event_row_id": row_id,
                                             "conversation_id": str(key), "envelope": envelope})
                        publish(producer, self.topic, messages)
                        with db:
                            db.executemany("UPDATE track_kafka_outbox SET published = 1 WHERE event_row_id = ?",
                                           ((row_id,) for row_id, _ in rows))
                self._error("producer")
                if not rows:
                    self.stop.wait(0.25)
            except (KafkaException, OSError, sqlite3.Error, ValueError) as error:
                self._error("producer", error)
                self.stop.wait(2)

    def _consume(self):
        while not self.stop.is_set():
            consumer = Consumer({
                "bootstrap.servers": self.bootstrap,
                "group.id": self.group,
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
                "enable.auto.offset.store": False,
                "session.timeout.ms": 10000,
            })
            try:
                consumer.subscribe([self.topic])
                while not self.stop.is_set():
                    record = consumer.poll(0.5)
                    if record is None:
                        continue
                    if record.error():
                        raise KafkaException(record.error())
                    try:
                        event = json.loads(record.value())
                    except (ValueError, TypeError):
                        event = None
                    if (isinstance(event, dict) and event.get("archive_id") == self.archive_id
                            and type(event.get("event_row_id")) is int and isinstance(event.get("envelope"), dict)):
                        transport = {"mode": "kafka", "topic": record.topic(),
                                     "partition": record.partition(), "offset": record.offset()}
                        if not self._process(event, transport):
                            break
                    for offset in consumer.commit(message=record, asynchronous=False):
                        if offset.error:
                            raise KafkaException(offset.error)
                    self._error("consumer")
            except (KafkaException, sqlite3.Error) as error:
                self._error("consumer", error)
                self.stop.wait(2)
            finally:
                consumer.close()

    def _process(self, record, transport):
        row_id, envelope = record["event_row_id"], record["envelope"]
        for retry_count in range(3):
            try:
                self.receiver.process_event(row_id, envelope, transport)
                return True
            except sqlite3.Error:
                raise
            except Exception as error:
                self._error("consumer", error)
                if retry_count == 2:
                    self.receiver.save_result(row_id, {
                        "status": "failed", "error_type": type(error).__name__,
                        "retry_count": retry_count, "transport": transport,
                    })
                    return True
                if self.stop.wait(2**retry_count):
                    return False
