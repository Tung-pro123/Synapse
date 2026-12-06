import json
import importlib.util
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

try:
    from websockets.sync.server import serve
except ModuleNotFoundError:
    serve = None


@unittest.skipIf(serve is None, "Install apps/dashboard/requirements.txt for WebSocket tests")
class TrackReceiverTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("confluent_kafka"), "Install streaming/requirements.txt")
    def test_kafka_outbox_is_durable_and_result_is_idempotent(self):
        from apps.dashboard.track2 import TrackReceiver

        envelope = {
            "type": "event", "event_id": "evt-retry", "business_event_id": "biz",
            "payload": {"conversation_id": "conv", "content": "Tập đó chiếu lúc mấy giờ?"},
        }
        with TemporaryDirectory() as directory:
            path = Path(directory) / "events.sqlite3"
            engine = Mock()
            engine.process_envelope.return_value = {"status": "processed", "event_id": "evt-original"}
            with patch("apps.dashboard.kafka_bridge.ensure_topics"), patch("threading.Thread.start"):
                receiver = TrackReceiver(path, engine=engine, kafka_bootstrap="localhost:9092")
                with closing(sqlite3.connect(path)) as db:
                    receiver._persist(db, receiver.stop, receiver.url, json.dumps(envelope), envelope)
                self.assertEqual(receiver.snapshot()["transport"]["pending_publish"], 1)
                first_group = receiver.kafka.group
                receiver.close()
                receiver = TrackReceiver(path, engine=engine, kafka_bootstrap="localhost:9092")
            self.assertEqual(receiver.kafka.group, first_group)
            self.assertEqual(receiver.snapshot()["transport"]["pending_publish"], 1)
            row_id = receiver.page()["events"][0]["id"]
            transport = {"mode": "kafka", "partition": 0, "offset": 9}
            receiver.process_event(row_id, envelope, transport)
            receiver.process_event(row_id, envelope, transport)
            self.assertEqual(receiver.event(row_id)["ai_result"]["event_id"], "evt-retry")
            self.assertEqual(receiver.event(row_id)["ai_result"]["transport"], transport)
            engine.process_envelope.assert_called_once_with(envelope)
            receiver.close()

    def test_switch_url_retains_retry_envelopes(self):
        from apps.dashboard.track2 import TrackReceiver

        client_messages = []

        def stream(code, event_ids):
            def send(socket):
                socket.send(json.dumps({"type": "connection_established", "track_code": code}))
                for index, event_id in enumerate(event_ids, start=1):
                    socket.send(json.dumps({
                        "type": "event", "event_id": event_id, "run_id": "run",
                        "business_event_id": "same-business-id", "sequence_number": index,
                        "event_time": "2026-12-06T07:30:00+07:00",
                        "payload": {"content": "Lịch chiếu tập 3?", "film_id": "film-3"},
                    }))
                client_messages.extend(socket)
            return send

        with TemporaryDirectory() as directory, \
                serve(stream("first", ["e1", "e2"]), "127.0.0.1", 0) as first, \
                serve(stream("second", ["e3"]), "127.0.0.1", 0) as second:
            for server in (first, second):
                threading.Thread(target=server.serve_forever, daemon=True).start()
            path = Path(directory) / "events.sqlite3"
            receiver = TrackReceiver(path)
            workers = []
            try:
                workers.append(receiver.start(f"ws://127.0.0.1:{first.socket.getsockname()[1]}"))
                state = self.wait_for_count(receiver, 2)
                self.assertEqual(state["session"]["track_code"], "first")
                workers.append(receiver.start(f"ws://127.0.0.1:{second.socket.getsockname()[1]}"))
                state = self.wait_for_count(receiver, 1)
                self.assertEqual(state["session"]["track_code"], "second")
                archive = TrackReceiver(path)
                self.assertEqual(archive.page(query="LỊCH CHIẾU")["total"], 3)
                self.assertEqual(len(archive.page(query="LỊCH CHIẾU")["events"]), 3)
                newest = archive.page()["events"][0]
                self.assertEqual(newest["event_id"], "e3")
                self.assertEqual(archive.event(newest["id"])["envelope"]["payload"]["film_id"], "film-3")
                self.assertEqual(len(archive.page(before=newest["id"])["events"]), 2)
                self.assertEqual(list(archive.export_events())[-1].count("\n"), 1)
                with closing(sqlite3.connect(path)) as db:
                    frames = [json.loads(row[0]) for row in db.execute(
                        "SELECT envelope FROM track_events ORDER BY id"
                    )]
                self.assertEqual([frame["event_id"] for frame in frames], ["e1", "e2", "e3"])
            finally:
                receiver.disconnect()
                for worker in workers:
                    worker.join(timeout=3)
                    self.assertFalse(worker.is_alive())
            self.assertEqual(receiver.snapshot()["status"], "idle")
            self.assertEqual(client_messages, [])

    def wait_for_count(self, receiver, count):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = receiver.snapshot()
            if state["count"] == count:
                return state
            time.sleep(0.02)
        self.fail(f"Receiver did not save {count} events: {receiver.snapshot()}")
