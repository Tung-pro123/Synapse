import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from dashboard_test_auth import register_viewer, sign_in_operator
from services.sync_and_eval import dashboard_api, db as db_mod


class ViewerProductLoopsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.dash_db = self.tmp_dir / "viewer_loops.sqlite3"
        self._orig_db = db_mod.DB_PATH
        self._orig_api_db = dashboard_api.DB_PATH
        db_mod.DB_PATH = self.dash_db
        dashboard_api.DB_PATH = self.dash_db

    def tearDown(self) -> None:
        db_mod.DB_PATH = self._orig_db
        dashboard_api.DB_PATH = self._orig_api_db
        self._tmp.cleanup()

    def test_public_ai_reply_two_way_support_moderation_and_viewer_account(self) -> None:
        async def noop_load(*_args, **_kwargs):
            return {}

        with (
            patch.dict(
                os.environ,
                {
                    "SYNAPSE_TRACK_DB": "",
                    "SYNAPSE_TRACK_URL": "",
                    "SYNAPSE_LLM_URL": "",
                    "SYNAPSE_ABSA_ENABLED": "0",
                    "SYNAPSE_COMMUNITY_ABSA_REPLY": "0",
                    "SYNAPSE_ABSA_TEACHER_ENABLED": "0",
                },
            ),
            patch.object(dashboard_api, "_ensure_official_kb_loaded", noop_load),
            patch.object(dashboard_api, "_sync_excel_and_reload_engines", noop_load),
        ):
            with TestClient(dashboard_api.app) as client:
                # Seed minimal KB film, episode, and schedule
                import asyncio

                async def _seed_kb() -> None:
                    async with db_mod.get_db(self.dash_db) as db:
                        await db.execute(
                            """
                            INSERT OR REPLACE INTO kb_films (
                                film_id, title, content_type, genre, runtime_minutes, synopsis, access_tier, status
                            ) VALUES ('FILM002', 'Chuyến Xe Cuối', 'series', 'Tâm lý', '45', 'Chuyến xe đêm.', 'PLUS', 'active')
                            """
                        )
                        await db.execute(
                            """
                            INSERT OR REPLACE INTO kb_episodes (
                                episode_id, film_id, season, episode_number, episode_title, runtime_minutes, available_from, is_finale
                            ) VALUES ('EP0021', 'FILM002', '1', '1', 'Khởi hành', '45', '2026-07-01 20:00:00', '0')
                            """
                        )
                        await db.execute(
                            """
                            INSERT OR REPLACE INTO kb_schedule_history (
                                schedule_id, film_id, episode_id, announced_at, scheduled_release_at, valid_from, valid_to, channel, note
                            ) VALUES ('SCH0021', 'FILM002', 'EP0021', '2026-06-01 09:00:00', '2026-07-01 20:00:00', '2026-06-01 00:00:00', '2027-01-01 00:00:00', 'LumaPlay App', 'Lịch chính thức')
                            """
                        )
                        await db.commit()

                asyncio.run(_seed_kb())

                v1 = register_viewer(client)
                v2 = register_viewer(client)
                h1 = {"Authorization": f"Bearer {v1['token']}"}
                h2 = {"Authorization": f"Bearer {v2['token']}"}

                # B1: Viewer can edit own profile and change password, still 403 on operator AI config
                self.assertEqual(client.get("/api/profile/ai-config", headers=h1).status_code, 403)
                prof = client.put(
                    "/api/profile",
                    headers=h1,
                    json={"email": "viewer_updated@synapse.local", "bio": "Thích phim tâm lý", "links": []},
                ).raise_for_status().json()
                self.assertEqual(prof["bio"], "Thích phim tâm lý")

                # A4 & B2: Film detail with episodes, schedule, video auto-resolve, and watch-state
                detail = client.get("/api/films/FILM002", headers=h1).raise_for_status().json()
                self.assertEqual(len(detail["episodes"]), 1)
                self.assertEqual(len(detail["schedules"]), 1)
                if (Path(__file__).resolve().parents[1] / "apps" / "dashboard" / "public" / "media" / "film002.mp4").is_file():
                    self.assertEqual(detail["video_url"], "/media/film002.mp4")

                ws = client.put(
                    "/api/films/FILM002/watch-state",
                    headers=h1,
                    json={"saved": True, "position_seconds": 3.5, "duration_seconds": 6.0},
                ).raise_for_status().json()
                self.assertTrue(ws["saved"])
                self.assertEqual(ws["position_seconds"], 3.5)

                # A1: Praise-only comment stays clean (no AI spam reply)
                praise = client.post(
                    "/api/films/FILM002/comments",
                    headers=h1,
                    json={"text": "Phim hay quá!", "request_id": str(uuid4())},
                ).raise_for_status().json()
                self.assertEqual(praise["public_ai_status"], "skipped")
                self.assertIsNone(praise["reply_text"])

                # A1: Actionable KB pricing/schedule question gets a clean published Synapse AI reply without raw [KB...] citations
                q_pub = client.post(
                    "/api/films/FILM002/comments",
                    headers=h2,
                    json={"text": "Gói PREMIUM mỗi tháng bao nhiêu tiền?", "request_id": str(uuid4())},
                ).raise_for_status().json()
                self.assertEqual(q_pub["public_ai_status"], "published")
                self.assertIn("179", q_pub["reply_text"] or "")
                self.assertNotIn("[KB", q_pub["reply_text"] or "")

                # A1: Unconfirmed schedule question publishes honest neutral confirmation notice
                unconfirmed = client.post(
                    "/api/films/FILM002/comments",
                    headers=h1,
                    json={"text": "Tập 99 phim Chuyến Xe Cuối khi nào chiếu?", "request_id": str(uuid4())},
                ).raise_for_status().json()
                self.assertEqual(unconfirmed["public_ai_status"], "published")
                self.assertIn("chưa có lịch", unconfirmed["reply_text"] or "")

                # A1: Service/billing complaint triggers clean handoff prompt without leaking details
                refund_c = client.post(
                    "/api/films/FILM002/comments",
                    headers=h1,
                    json={"text": "Mình bị trừ tiền hai lần gói PLUS, làm sao hoàn tiền?", "request_id": str(uuid4())},
                ).raise_for_status().json()
                self.assertEqual(refund_c["public_ai_status"], "handoff")
                self.assertTrue(refund_c["needs_private_support"])
                self.assertIn("Chat riêng với hỗ trợ", refund_c["reply_text"])

                # A1: Spoiler comment suppresses AI reply and sets is_spoiler flag
                spoil_c = client.post(
                    "/api/films/FILM002/comments",
                    headers=h2,
                    json={"text": "Đoạn cuối nhân vật chính quay xe", "request_id": str(uuid4()), "is_spoiler": True},
                ).raise_for_status().json()
                self.assertTrue(spoil_c["is_spoiler"])
                self.assertEqual(spoil_c["public_ai_status"], "skipped")

                # A1: Edit comment into pure praise clears handoff/reply
                patched = client.patch(
                    f"/api/films/FILM002/comments/{refund_c['id']}",
                    headers=h1,
                    json={"text": "Nhạc phim hay tuyệt"},
                ).raise_for_status().json()
                self.assertEqual(patched["public_ai_status"], "skipped")

                # A5: Pagination via before_rowid & X-Has-More
                page_resp = client.get("/api/films/FILM002/comments?limit=2", headers=h1)
                self.assertEqual(page_resp.status_code, 200)
                self.assertEqual(page_resp.headers.get("X-Has-More"), "true")
                oldest_rowid = int(page_resp.headers["X-Oldest-Rowid"])
                older = client.get(
                    f"/api/films/FILM002/comments?before_rowid={oldest_rowid}&limit=10",
                    headers=h1,
                ).raise_for_status().json()
                self.assertEqual(len(older), 3)
                self.assertEqual(older[0]["id"], praise["id"])

                # A3: Report spam + Operator moderation queue + delete comment
                client.post(
                    f"/api/films/FILM002/comments/{spoil_c['id']}/report",
                    headers=h1,
                    json={"reason": "spoiler"},
                ).raise_for_status()
                self.assertEqual(client.get("/api/moderation/reports", headers=h1).status_code, 403)

                op_h = sign_in_operator(client)
                client.post("/api/analytics/absa/flush", headers=op_h).raise_for_status()
                absa_before = client.get("/api/films/FILM002/absa", headers=op_h).raise_for_status().json()
                self.assertEqual(absa_before["denominator_public_comments"], 5)

                reports = client.get("/api/moderation/reports?status=pending", headers=op_h).raise_for_status().json()
                self.assertEqual(reports["total"], 1)
                self.assertEqual(reports["items"][0]["message_id"], spoil_c["id"])

                client.post(
                    f"/api/moderation/reports/{spoil_c['id']}/resolve",
                    headers=op_h,
                    json={"action": "remove", "reason": "Confirmed spam/spoiler"},
                ).raise_for_status()
                client.post("/api/analytics/absa/flush", headers=op_h).raise_for_status()

                # Removed comment disappears from public comments & ABSA public stats
                remaining_ids = {c["id"] for c in client.get("/api/films/FILM002/comments", headers=h1).json()}
                self.assertNotIn(spoil_c["id"], remaining_ids)
                absa_after = client.get("/api/films/FILM002/absa", headers=op_h).raise_for_status().json()
                self.assertEqual(absa_after["denominator_public_comments"], 4)

                # A5: Non-owner viewer cannot delete someone else's comment; owner can delete own comment
                self.assertEqual(
                    client.delete(f"/api/films/FILM002/comments/{praise['id']}", headers=h2).status_code,
                    403,
                )
                client.delete(f"/api/films/FILM002/comments/{praise['id']}", headers=h1).raise_for_status()
                remaining_after_del = {c["id"] for c in client.get("/api/films/FILM002/comments", headers=h1).json()}
                self.assertNotIn(praise["id"], remaining_after_del)

                # A2: Two-way support chat -> Operator resolves escalation -> Viewer sees human_reply
                sup = client.post(
                    "/api/films/FILM002/support",
                    headers=h1,
                    json={"text": "Mình bị trừ tiền hai lần gói tháng này, hoàn giúp mình", "request_id": str(uuid4())},
                ).raise_for_status().json()
                # Verify per-comment ABSA inspector lists public comments only (never private support) & blocks viewers
                self.assertEqual(client.get("/api/analytics/absa/comments", headers=h1).status_code, 403)
                absa_list = client.get("/api/analytics/absa/comments?film_id=FILM002", headers=op_h).raise_for_status().json()
                listed_ids = {item["message_id"] for item in absa_list["items"]}
                self.assertNotIn(sup["id"], listed_ids)
                self.assertNotIn(spoil_c["id"], listed_ids)
                self.assertGreaterEqual(absa_list["count"], 1)
                esc_list = client.get("/api/escalations?status=pending", headers=op_h).raise_for_status().json()
                esc_ticket = next(t for t in esc_list if t["message_id"] == sup["id"])
                client.post(
                    f"/api/escalations/{esc_ticket['id']}/resolve",
                    headers=op_h,
                    json={
                        "status": "edited_sent",
                        "human_reply": "CSKH đã xác nhận giao dịch lặp và hoàn lại tiền trong 24h.",
                        "reviewed_by": "operator_test",
                    },
                ).raise_for_status()

                viewer_sup = client.get("/api/films/FILM002/support", headers=h1).raise_for_status().json()
                self.assertEqual(len(viewer_sup), 1)
                self.assertEqual(viewer_sup[0]["escalation_status"], "edited_sent")
                self.assertIn("hoàn lại tiền trong 24h", viewer_sup[0]["human_reply"])

    def test_live_room_websocket_catchup_slow_mode_and_moderation(self) -> None:
        async def noop_load(*_args, **_kwargs):
            return {}

        with (
            patch.dict(os.environ, {"SYNAPSE_TRACK_DB": "", "SYNAPSE_TRACK_URL": "", "SYNAPSE_LLM_URL": ""}),
            patch.object(dashboard_api, "_ensure_official_kb_loaded", noop_load),
            patch.object(dashboard_api, "_sync_excel_and_reload_engines", noop_load),
        ):
            with TestClient(dashboard_api.app) as client:
                import asyncio

                async def _seed_film() -> None:
                    async with db_mod.get_db(self.dash_db) as db:
                        await db.execute(
                            "INSERT OR REPLACE INTO kb_films (film_id, title, genre, runtime_minutes, synopsis) VALUES ('FILM002', 'Chuyến Xe Cuối', 'Tâm lý', '45', 'Test')"
                        )
                        await db.commit()

                asyncio.run(_seed_film())
                v1 = register_viewer(client)
                v2 = register_viewer(client)
                h1 = {"Authorization": f"Bearer {v1['token']}"}
                h2 = {"Authorization": f"Bearer {v2['token']}"}
                op_h = sign_in_operator(client)

                # Viewer cannot create live room; Operator creates room with slow mode 30s & spoiler filter ON
                self.assertEqual(
                    client.post("/api/rooms", headers=h1, json={"film_id": "FILM002", "title": "Fail"}).status_code,
                    403,
                )
                room = client.post(
                    "/api/rooms",
                    headers=op_h,
                    json={
                        "film_id": "FILM002",
                        "title": "Công chiếu tập cuối",
                        "slow_mode_seconds": 30,
                        "spoiler_filter_enabled": True,
                    },
                ).raise_for_status().json()
                rid = room["room_id"]

                # Viewer 1 connects over WebSocket and receives live room_message when Viewer 2 posts
                req_dup = str(uuid4())
                with client.websocket_connect(f"/ws/rooms/{rid}") as ws1:
                    ws1.send_text(json.dumps({"token": v1["token"], "after_seq": 0}))
                    catchup = ws1.receive_json()
                    self.assertEqual(catchup["type"], "room_catchup")
                    _presence = ws1.receive_json()

                    sent = client.post(
                        f"/api/rooms/{rid}/messages",
                        headers=h2,
                        json={"text": "Chào mọi người tối nay!", "request_id": req_dup},
                    ).raise_for_status().json()
                    self.assertFalse(sent["duplicate"])
                    seq1 = sent["message"]["seq"]

                    # Retry same request_id bypasses slow mode & deduplicates
                    dup = client.post(
                        f"/api/rooms/{rid}/messages",
                        headers=h2,
                        json={"text": "Chào mọi người tối nay!", "request_id": req_dup},
                    ).raise_for_status().json()
                    self.assertTrue(dup["duplicate"])
                    self.assertEqual(dup["message"]["seq"], seq1)

                    # New message immediately hits 429 slow mode
                    slow_resp = client.post(
                        f"/api/rooms/{rid}/messages",
                        headers=h2,
                        json={"text": "Nhắn thêm cái nữa", "request_id": str(uuid4())},
                    )
                    self.assertEqual(slow_resp.status_code, 429)

                    # WS receives live broadcast of seq1
                    frame = ws1.receive_json()
                    self.assertEqual(frame["type"], "room_message")
                    self.assertEqual(frame["data"]["seq"], seq1)

                # Viewer 1 sends message with spoiler keywords -> auto-marked hidden_spoiler
                spoil_msg = client.post(
                    f"/api/rooms/{rid}/messages",
                    headers=h1,
                    json={"text": "Cẩn thận đoạn kết thủ phạm là ông bảo vệ", "request_id": str(uuid4())},
                ).raise_for_status().json()["message"]
                self.assertTrue(spoil_msg["is_spoiler"])
                self.assertEqual(spoil_msg["moderation_status"], "hidden_spoiler")

                # Reconnect catch-up replay starting after seq1 recovers missed message strictly ordered
                with client.websocket_connect(f"/ws/rooms/{rid}") as ws_reconnect:
                    ws_reconnect.send_text(json.dumps({"token": v1["token"], "after_seq": seq1}))
                    catchup2 = ws_reconnect.receive_json()
                    self.assertEqual(catchup2["type"], "room_catchup")
                    seqs = [m["seq"] for m in catchup2["data"]["messages"]]
                    self.assertEqual(seqs, [spoil_msg["seq"]])

                # Operator pins seq1, then removes spoil_msg
                client.post(
                    f"/api/rooms/{rid}/messages/{seq1}/moderate",
                    headers=op_h,
                    json={"action": "pin"},
                ).raise_for_status()
                room_after_pin = client.get(f"/api/rooms/{rid}", headers=h1).raise_for_status().json()["room"]
                self.assertEqual(room_after_pin["pinned_seq"], seq1)
                self.assertEqual(room_after_pin["pinned_message"]["text"], "Chào mọi người tối nay!")

                client.post(
                    f"/api/rooms/{rid}/messages/{spoil_msg['seq']}/moderate",
                    headers=op_h,
                    json={"action": "remove"},
                ).raise_for_status()
                replay = client.get(f"/api/rooms/{rid}/messages?after_seq=0", headers=h1).raise_for_status().json()
                self.assertEqual([m["seq"] for m in replay["messages"]], [seq1])
