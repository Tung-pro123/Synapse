"""Prepare and serve a fresh local Synapse demo from the repository root."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
from uuid import uuid4


def configure_demo(directory: Path, *, use_model: bool, absa_reply: bool = True, playback_alerts: bool = False) -> None:
    model_directory = Path("tmp/sentiment-models/visobert-absa-v2").resolve()
    os.environ.update(
        SYNAPSE_ISOLATED_DEMO="1",
        SYNAPSE_DASHBOARD_DB=str(directory / "dashboard.sqlite3"),
        SYNAPSE_KB_PATH=str(directory / "kb"),
        SYNAPSE_TRACK_DB="",
        SYNAPSE_TRACK_URL="",
        SYNAPSE_LLM_URL="",
        SYNAPSE_USE_ENV_FALLBACK_LLM="0",
        SYNAPSE_ABSA_TEACHER_ENABLED="0",
        SYNAPSE_ABSA_SHADOW_FILMS="",
        SYNAPSE_ABSA_ENABLED="1" if use_model else "0",
        SYNAPSE_ABSA_MODEL_DIR=str(model_directory),
        SYNAPSE_ABSA_DEVICE="cpu",
        SYNAPSE_COMMUNITY_ABSA_REPLY="1" if absa_reply else "0",
        SYNAPSE_PLAYBACK_ALERTS="1" if playback_alerts else "0",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        OMP_NUM_THREADS="2",
        MKL_NUM_THREADS="2",
    )


async def prepare_demo(directory: Path) -> list[tuple[str, str]]:
    from services.sync_and_eval import dashboard_api as api
    from services.sync_and_eval.load_official_data import load_all

    await load_all(api.DB_PATH, export_dir=directory / "kb")
    accounts = []
    async with api.get_db() as db:
        catalog = await db.execute(
            "SELECT film_id, content_type FROM kb_films WHERE film_id IN ('FILM001', 'FILM002')"
        )
        if dict(await catalog.fetchall()) != {"FILM001": "series", "FILM002": "movie"}:
            raise ValueError("Expected FILM001 (series) and FILM002 (movie) in demo workbooks")
        schedule = await db.execute(
            "SELECT 1 FROM kb_schedule_history WHERE schedule_id='SCH0001' AND film_id='FILM001'"
        )
        if not await schedule.fetchone():
            raise ValueError("Demo workbooks lack SCH0001 for FILM001")
        for username, role in (("viewer_a", "viewer"), ("viewer_b", "viewer"), ("operator_demo", "operator")):
            email = username + "@synapse.test"
            password = "Demo1!" + secrets.token_hex(12)
            await db.execute(
                "INSERT INTO users (username,email,password_hash,role,created_at) VALUES (?,?,?,?,?)",
                (username, email, api.hash_password(password), role, api.utc_now_iso()),
            )
            accounts.append((email, password))
        await db.commit()
    return accounts


def run_smoke(directory: Path, accounts: list[tuple[str, str]], use_model: bool) -> None:
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from services.sync_and_eval import dashboard_api as api

    with TestClient(api.app) as client:
        def sign_in(account: tuple[str, str]) -> dict[str, str]:
            username, password = account
            response = client.post("/api/auth/login", json={"username": username, "password": password})
            return {"Authorization": "Bearer " + response.raise_for_status().json()["token"]}

        viewer, other, operator = map(sign_in, accounts)
        endpoint = "/api/films/FILM001"
        cases = (
            "Phim hay, nhưng app cứ đứng hình. Tập 1 phim Frost & Glow chiếu lúc mấy giờ?",
            "Phim hay nhưng app cứ đứng hình",
            "Phim này có hay không?",
            "Hay quá, tập sau khi nào ra?",
            "Hay ghê, đợi 40 phút vẫn chưa vào được 🙃",
            "Tập 1 phim Frost & Glow chiếu lúc mấy giờ?",
            "Tập 99 phim Frost & Glow khi nào chiếu?",
            "Mình bị trừ tiền hai lần gói PLUS, làm sao hoàn tiền?",
        )
        records = {}
        for text in cases:
            with patch.object(api, "utc_now_iso", return_value="2026-12-14T03:00:00+00:00"):
                result = client.post(endpoint + "/comments", headers=viewer,
                                     json={"text": text, "request_id": str(uuid4())}).raise_for_status().json()
            records[result["id"]] = {"text": text, "reply_status": result["public_ai_status"],
                                     "reply": result["reply_text"]}
        client.post("/api/analytics/absa/flush", headers=operator).raise_for_status()
        shared = client.get(endpoint + "/comments", headers=other).raise_for_status().json()
        for row in shared:
            if row["id"] in records:
                records[row["id"]].update(reply_status=row["public_ai_status"], reply=row["reply"])
        analyses = client.get("/api/analytics/absa/comments?film_id=FILM001", headers=operator)
        for row in analyses.raise_for_status().json()["items"]:
            records[row["message_id"]].update({key: row[key] for key in (
                "content_version", "analysis_version", "status", "routing", "created_at",
                "latency_ms", "intents", "opinions",
            )})
        (directory / "smoke.json").write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        if any("analysis_version" not in row for row in records.values()):
            raise ValueError("Missing demo analysis")
        if use_model and any(row["routing"] == "fallback_deterministic" for row in records.values()):
            raise ValueError("ViSoBERT failed to load. See smoke.json for fallback results")
        schedule = next(row for row in records.values() if row["text"] == "Tập 1 phim Frost & Glow chiếu lúc mấy giờ?")
        if "24/09/2026" not in (schedule["reply"] or ""):
            raise ValueError("Unexpected schedule in demo response")
        if not set(records).issubset({row["id"] for row in shared}):
            raise ValueError("The other viewer cannot see the public comments")
        support = client.post(endpoint + "/support", headers=viewer, json={
            "text": cases[-1], "request_id": str(uuid4()),
        }).raise_for_status().json()
        shared = client.get(endpoint + "/comments", headers=other).raise_for_status().json()
        if support["id"] in {row["id"] for row in shared}:
            raise ValueError("Support message appeared in public comments")
        if os.environ["SYNAPSE_PLAYBACK_ALERTS"] == "1":
            smoke_playback_alerts(client, viewer, other, operator)


def smoke_playback_alerts(client, viewer, other, operator) -> None:
    def register():
        name = "viewer_" + uuid4().hex[:10]
        result = client.post("/api/auth/register", json={
            "username": name, "email": f"{name}@synapse.test", "password": "Demo1!" + secrets.token_hex(8),
        }).raise_for_status().json()
        return {"Authorization": "Bearer " + result["token"]}

    def playback_report(headers):
        client.post("/api/films/FILM002/comments", headers=headers, json={
            "text": "App cứ đứng hình", "request_id": str(uuid4()),
        }).raise_for_status()
        client.post("/api/analytics/absa/flush", headers=operator).raise_for_status()

    def active_alerts():
        rows = client.get("/api/analytics/playback-alerts", headers=operator).raise_for_status().json()["items"]
        return [row for row in rows if row["status"] == "active" and row["film_id"] == "FILM002"]

    third, fourth = register(), register()
    for account in (viewer, viewer, other):
        playback_report(account)
    if active_alerts():
        raise ValueError("Repeated reports from one viewer inflated the alert threshold")
    playback_report(third)
    triggered = active_alerts()
    if len(triggered) != 1 or triggered[0]["viewer_count"] != 3:
        raise ValueError("Three viewers did not generate one playback alert")
    alert_id = triggered[0]["alert_id"]
    playback_report(fourth)
    updated = active_alerts()
    if [(row["alert_id"], row["viewer_count"]) for row in updated] != [(alert_id, 4)]:
        raise ValueError("Fourth report did not update the existing playback alert")
    seen = f"/api/analytics/playback-alerts/{alert_id}/seen"
    if client.post(seen, headers=viewer).status_code != 403:
        raise ValueError("A viewer could acknowledge an operator alert")
    client.post(seen, headers=operator).raise_for_status()
    if not active_alerts()[0]["seen_at"]:
        raise ValueError("Operator acknowledgement was not persisted")


def run_demo_backend(backend_port: int) -> None:
    import uvicorn
    from services.sync_and_eval.dashboard_api import _get_fallback_engine
    from services.streaming.sentiment_runtime import analyze_comment_absa

    _get_fallback_engine()
    if os.environ.get("SYNAPSE_ABSA_ENABLED") == "1":
        warmup = analyze_comment_absa("Chào mọi người", allow_llm=False)
        if warmup["routing"] == "fallback_deterministic":
            raise ValueError("ViSoBERT failed to load during demo startup")
        print(f"Model: {warmup['model_version']}", flush=True)
    uvicorn.run("services.sync_and_eval.dashboard_api:app", host="127.0.0.1", port=backend_port, workers=1)


def serve_demo(backend_port: int, frontend_port: int, vite: Path) -> None:

    frontend_env = {**os.environ, "SYNAPSE_VITE_BACKEND": f"http://127.0.0.1:{backend_port}",
                    "VITE_API_BASE_URL": ""}
    frontend = subprocess.Popen(
        ["node", str(vite.resolve()), "--host", "127.0.0.1", "--port", str(frontend_port), "--strictPort"],
        cwd="apps/dashboard", env=frontend_env,
    )
    try:
        run_demo_backend(backend_port)
    finally:
        if frontend.poll() is None:
            frontend.terminate()
            frontend.wait(timeout=10)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("tmp/demo"))
    parser.add_argument("--run-id", default=uuid4().hex[:12])
    parser.add_argument("--backend-port", type=int, default=8010)
    parser.add_argument("--frontend-port", type=int, default=5190)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare-only", action="store_true")
    mode.add_argument("--smoke", action="store_true")
    parser.add_argument("--mode", choices=("fixture", "visobert"), default="fixture")
    reply_mode = parser.add_mutually_exclusive_group()
    reply_mode.add_argument("--absa-reply", dest="absa_reply", action="store_true",
                            help="Use background ABSA to route public replies (default)")
    reply_mode.add_argument("--sync-reply", dest="absa_reply", action="store_false",
                            help="Use the legacy synchronous public reply flow")
    parser.set_defaults(absa_reply=True)
    parser.add_argument("--playback-alerts", action="store_true", help="Show clustered playback reports to operators")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", args.run_id):
        parser.error("Invalid run ID")
    vite = Path("apps/dashboard/node_modules/vite/bin/vite.js")
    if not (args.prepare_only or args.smoke):
        if not vite.is_file() or not shutil.which("node"):
            parser.error("Install the dashboard dependencies before serving")
        if args.frontend_port == args.backend_port:
            parser.error("Use separate frontend and backend ports")
        for port in (args.frontend_port, args.backend_port):
            try:
                with socket.socket() as probe:
                    probe.bind(("127.0.0.1", port))
            except (OSError, OverflowError):
                parser.error(f"Port {port} is unavailable")
    use_model = args.mode == "visobert"
    model = Path("tmp/sentiment-models/visobert-absa-v2")
    if use_model and not ((model / "best_model.pt").is_file() and (model / "tokenizer").is_dir()):
        parser.error("ViSoBERT checkpoint is missing. Use fixture mode or provide the local v2 checkpoint")
    directory = (args.root / args.run_id).resolve()
    try:
        directory.mkdir(parents=True)
        configure_demo(directory, use_model=use_model, absa_reply=args.absa_reply, playback_alerts=args.playback_alerts)
        accounts = asyncio.run(prepare_demo(directory))
        if args.smoke:
            run_smoke(directory, accounts, use_model)
            print(directory / "smoke.json")
        else:
            print(f"Demo DB: {directory / 'dashboard.sqlite3'}")
            for email, password in accounts:
                print(f"{email}  {password}")
            if not args.prepare_only:
                print(f"Dashboard: http://127.0.0.1:{args.frontend_port}/login", flush=True)
                serve_demo(args.backend_port, args.frontend_port, vite)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
