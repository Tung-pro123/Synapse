import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from dashboard_test_auth import register_viewer, sign_in_operator
from services.sync_and_eval import dashboard_api as api, db


class CommunityWorkerTests(unittest.TestCase):
    def test_comment_is_visible_while_analysis_waits_and_removed_revision_stays_hidden(self):
        release = Event()
        started = Event()
        original = api.analyze_comment_absa
        load_engine = api._get_fallback_engine

        def initialize_engine():
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return load_engine()
            raise AssertionError("Initializing the knowledge base blocked the server event loop")

        def held_analysis(*args, **kwargs):
            started.set()
            if not release.wait(10):
                raise TimeoutError("Test did not release ABSA worker")
            return original(*args, **kwargs)

        async def load_catalog():
            await api.load_official_kb(db_path=api.DB_PATH, export_json=False)

        with TemporaryDirectory() as directory:
            path = Path(directory) / "worker.sqlite3"
            settings = {
                "SYNAPSE_ABSA_ENABLED": "0",
                "SYNAPSE_ABSA_TEACHER_ENABLED": "0", "SYNAPSE_ISOLATED_DEMO": "1", "SYNAPSE_TRACK_DB": "",
            }
            with (
                patch.dict("os.environ", settings),
                patch.object(api, "DB_PATH", path), patch.object(db, "DB_PATH", path),
                patch.object(api, "_ensure_official_kb_loaded", load_catalog),
                patch.object(api, "analyze_comment_absa", held_analysis),
                patch.object(api, "_get_fallback_engine", initialize_engine),
                patch.object(api, "run_demo_query", side_effect=AssertionError("Public POST waited for the response engine")) as sync_query,
                TestClient(api.app) as client,
            ):
                os.environ.pop("SYNAPSE_COMMUNITY_ABSA_REPLY", None)
                os.environ.pop("SYNAPSE_ABSA_SHADOW_FILMS", None)
                viewer = {"Authorization": "Bearer " + register_viewer(client)["token"]}
                other_viewer = {"Authorization": "Bearer " + register_viewer(client)["token"]}
                sign_in_operator(client)
                endpoint = "/api/films/FILM001/comments"
                text = "Tập 1 phim Frost & Glow chiếu lúc mấy giờ?"
                try:
                    result = client.post(endpoint, headers=viewer, json={
                        "text": text, "request_id": str(uuid4()),
                    }).raise_for_status().json()
                    sync_query.assert_not_called()
                    self.assertTrue(started.wait(5))
                    self.assertEqual(result["public_ai_status"], "pending")
                    pending = client.get(endpoint, headers=other_viewer).raise_for_status().json()[0]
                    self.assertEqual((pending["id"], pending["text"], pending["reply"]), (result["id"], text, None))
                    pending_labels = client.get("/api/analytics/absa/comments?status=pending").raise_for_status().json()
                    self.assertEqual([row["message_id"] for row in pending_labels["items"]], [result["id"]])
                finally:
                    release.set()
                client.post("/api/analytics/absa/flush").raise_for_status()
                completed = client.get(endpoint, headers=viewer).raise_for_status().json()[0]
                self.assertIn("24/09/2026", completed["reply"])
                self.assertNotIn("rag_sources", completed)
                self.assertEqual(client.get("/api/analytics/absa/comments", headers=viewer).status_code, 403)
                rows = client.get("/api/analytics/absa/comments").raise_for_status().json()["items"]
                self.assertEqual(rows[0]["public_reply_trace"]["sources"], ["SCH0001"])

                release.clear()
                started.clear()
                try:
                    removed = client.post(endpoint, headers=viewer, json={
                        "text": text, "request_id": str(uuid4()),
                    }).raise_for_status().json()
                    self.assertTrue(started.wait(5))
                    client.delete(f"{endpoint}/{removed['id']}", headers=viewer).raise_for_status()
                finally:
                    release.set()
                client.post("/api/analytics/absa/flush").raise_for_status()
                self.assertEqual(len(client.get(endpoint, headers=viewer).raise_for_status().json()), 1)
