from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from dashboard_test_auth import register_viewer
from services.sync_and_eval import dashboard_api as api, db


class CommunityRetryTests(unittest.TestCase):
    def test_retry_preserves_current_text_and_rejects_changed_payload(self):
        async def load_demo_catalog():
            await api.load_official_kb(db_path=api.DB_PATH, export_json=False)

        async def skip_sync(*args, **kwargs):
            return None

        with TemporaryDirectory() as directory:
            path = Path(directory) / "community.sqlite3"
            settings = {
                "SYNAPSE_ABSA_ENABLED": "0", "SYNAPSE_ABSA_TEACHER_ENABLED": "0",
                "SYNAPSE_TRACK_DB": "", "SYNAPSE_ISOLATED_DEMO": "1",
            }
            with (
                patch.dict("os.environ", settings),
                patch.object(api, "DB_PATH", path), patch.object(db, "DB_PATH", path),
                patch.object(api, "_ensure_official_kb_loaded", load_demo_catalog),
                patch.object(api, "_sync_excel_and_reload_engines", skip_sync),
                TestClient(api.app) as client,
            ):
                user = register_viewer(client)
                headers = {"Authorization": "Bearer " + user["token"]}
                endpoint = "/api/films/FILM001/comments"
                request = {"request_id": str(uuid4()), "text": "Tập 1 phim Frost & Glow chiếu lúc mấy giờ?"}
                created = client.post(endpoint, headers=headers, json=request).raise_for_status().json()
                url = f"{endpoint}/{created['id']}"
                client.patch(url, headers=headers, json={"text": "Phim hay quá!"}).raise_for_status()
                client.post(endpoint, headers=headers, json=request).raise_for_status()
                rows = client.get(endpoint, headers=headers).raise_for_status().json()
                self.assertEqual([(row["text"], row["reply"]) for row in rows], [("Phim hay quá!", None)])
                changed = client.post(endpoint, headers=headers, json={**request, "text": "Different"})
                self.assertEqual(changed.status_code, 409)
                client.delete(url, headers=headers).raise_for_status()
                self.assertEqual(client.post(endpoint, headers=headers, json=request).status_code, 410)
                duplicate = {"request_id": str(uuid4()), "text": "Bình luận mới"}
                with ThreadPoolExecutor(max_workers=2) as pool:
                    replies = list(pool.map(
                        lambda _: client.post(endpoint, headers=headers, json=duplicate).raise_for_status().json(),
                        range(2),
                    ))
                self.assertEqual(replies[0]["id"], replies[1]["id"])
                self.assertEqual(len(client.get(endpoint, headers=headers).raise_for_status().json()), 1)
