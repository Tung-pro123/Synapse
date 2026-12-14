"""Drive the two-viewer Synapse demo in Chromium using isolated data."""

import argparse
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from uuid import uuid4

from scripts.synapse_demo import configure_demo, prepare_demo

COMMENT = "Phim hay, nhưng app cứ đứng hình. Tập 1 phim Frost & Glow chiếu lúc mấy giờ?"
SUPPORT = "Mình bị trừ tiền hai lần gói PLUS, làm sao hoàn tiền?"


@contextmanager
def start_process(command, *, cwd=None, log=None):
    child = subprocess.Popen(command, cwd=cwd, stdout=log or subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=15)


def wait_for_server(url, child, expected_status=200, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(f"Process exited before serving {url}")
        try:
            with urlopen(url, timeout=1) as response:
                if response.status == expected_status:
                    return
        except HTTPError as error:
            if error.code == expected_status:
                return
        except (URLError, TimeoutError):
            pass
        time.sleep(0.2)
    raise TimeoutError(url)


def rehearsal(browser, origin, accounts, artifacts, index, record):
    from playwright.sync_api import expect, TimeoutError as BrowserTimeout

    timing = {}
    artifacts.mkdir()
    viewer, _, operator = accounts
    contexts = [browser.new_context(
        viewport={"width": 1280, "height": 840},
        **({"record_video_dir": artifacts / role} if record else {}),
    ) for role in ("viewer", "operator")]
    viewer_context, operator_context = contexts

    def login(context, account, path):
        response = context.request.post(origin + "/api/auth/login", data=dict(zip(("username", "password"), account)))
        if not response.ok:
            raise RuntimeError("Demo login failed")
        token = response.json()["token"]
        context.add_init_script("localStorage.setItem('synapse_token'," + json.dumps(token) + ")")
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())
        page = context.new_page()
        page.goto(origin + path)
        return page, {"Authorization": "Bearer " + token}

    try:
        a, viewer_headers = login(viewer_context, viewer, "/phim?film=FILM001")
        b, operator_headers = login(operator_context, operator, "/trends")
        endpoint = origin + "/api/films/FILM001"

        def stats():
            r = operator_context.request.get(endpoint + "/absa", headers=operator_headers).json()
            return tuple(r[key] for key in ("processed_comments", "film_praise_comments", "playback_issue_comments"))

        def send(text):
            a.get_by_role("textbox", name="Bình luận", exact=True).fill(text)
            started = time.monotonic()
            with a.expect_response(lambda r: r.url == endpoint + "/comments" and r.request.method == "POST") as pending:
                a.get_by_role("button", name="Đăng bình luận").click()
            response = pending.value
            if not response.ok:
                raise RuntimeError(f"Comment POST returned {response.status}")
            return response.json()["id"], started, time.monotonic()

        def wait_for_analysis(comment_id, timeout=45):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    rows = operator_context.request.get(origin + "/api/analytics/absa/comments?film_id=FILM001",
                                                        headers=operator_headers, timeout=10000).json()["items"]
                except BrowserTimeout:
                    continue
                row = next((row for row in rows if row["message_id"] == comment_id and row["status"] != "pending"), None)
                if row:
                    return row
                time.sleep(0.2)
            raise TimeoutError("No completed analysis for " + comment_id)

        verify_viewer_acl = viewer_context.request.get(origin + "/api/analytics/absa/comments", headers=viewer_headers)
        if verify_viewer_acl.status != 403:
            raise RuntimeError("Viewer could browse operator analytics")
        baseline = stats()
        if index == 3 and baseline[0] != 3:
            raise RuntimeError(f"Demo comments were not preserved after restart: {baseline}")

        message_id, started, accepted = send(COMMENT)
        timing["post_ms"] = round((accepted - started) * 1000)
        analysis = wait_for_analysis(message_id)
        timing["post_to_analysis_ms"] = round((time.monotonic() - accepted) * 1000)
        expect(a.locator(f'[data-comment-id="{message_id}"]').get_by_text(
            "00:00 ngày 24/09/2026", exact=False)).to_be_visible(timeout=25000)
        review_button = b.locator(f'[data-comment-id="{message_id}"]').get_by_role("button", name="Duyệt nhãn")
        expect(review_button).to_be_visible(timeout=20000)
        timing["post_to_operator_ui_ms"] = round((time.monotonic() - accepted) * 1000)
        if not analysis["has_playback_issue"]:
            review_button.click()
            dialog = b.get_by_role("dialog", name="Duyệt nhãn bình luận")
            expect(dialog.get_by_label("Bình luận gốc")).to_have_value(COMMENT)
            dialog.get_by_role("button", name="Thêm ý kiến").click()
            dialog.get_by_label("Khía cạnh").last.select_option("playback")
            dialog.get_by_label("Cảm xúc").last.select_option("negative")
            dialog.get_by_label("Đoạn bằng chứng").last.fill("app cứ đứng hình")
            with b.expect_response(lambda r: r.url.endswith("/absa/" + message_id) and r.request.method == "PUT") as saved:
                dialog.get_by_role("button", name="Lưu nhãn đang xem").click()
            if not saved.value.ok:
                raise RuntimeError("Operator could not correct the model result")
            expect(dialog).not_to_be_visible()
        desired = tuple(value + 1 for value in baseline)
        if stats() != desired:
            raise RuntimeError(f"Expected one new comment, praise and issue: {stats()} vs {desired}")
        a.screenshot(path=artifacts / "viewer.png")
        b.get_by_text("Phân tích cảm xúc (ABSA)", exact=True).scroll_into_view_if_needed()
        b.screenshot(path=artifacts / "operator.png")

        question, _, _ = send("Phim này có hay không?")
        if wait_for_analysis(question)["has_film_praise"] or stats()[1:] != desired[1:]:
            raise RuntimeError("Question increased praise or playback count")
        missing, _, _ = send("Tập 99 phim Frost & Glow khi nào chiếu?")
        wait_for_analysis(missing)
        expect(a.locator(f'[data-comment-id="{missing}"]').get_by_text(
            "chưa có lịch phát sóng chính thức", exact=False)).to_be_visible(timeout=25000)
        pre_support = stats()
        a.get_by_role("button", name="Hỗ trợ", exact=True).click()
        a.get_by_placeholder("Nhập tin nhắn...").fill(SUPPORT)
        with a.expect_response(lambda r: r.url == endpoint + "/support" and r.request.method == "POST") as pending:
            a.get_by_role("button", name="Gửi", exact=True).click()
        if not pending.value.ok:
            raise RuntimeError("Support POST failed")
        expect(a.get_by_text(SUPPORT, exact=True).last).to_be_visible()
        support_id = pending.value.json()["id"]
        public = viewer_context.request.get(endpoint + "/comments", headers=viewer_headers).json()
        if stats() != pre_support or support_id in {row["id"] for row in public}:
            raise RuntimeError("Private support affected public data")
        if len([row for row in public if row["id"] == message_id]) != 1:
            raise RuntimeError("Duplicate public comment")
        return {"run": index, "model": analysis["analysis_version"], "timing": timing,
                "baseline": baseline, "final": pre_support, "corrected_playback": not analysis["has_playback_issue"]}
    finally:
        for context in contexts:
            context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", type=Path, required=True)
    parser.add_argument("--backend-port", type=int, default=18010)
    parser.add_argument("--frontend-port", type=int, default=15190)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright

    root = (Path("tmp/demo") / ("browser-" + uuid4().hex[:10])).resolve()
    origin = f"http://127.0.0.1:{args.frontend_port}"
    backend = f"http://127.0.0.1:{args.backend_port}"
    os.environ.update(SYNAPSE_VITE_BACKEND=backend, VITE_API_BASE_URL="")
    vite = (Path("apps/dashboard") / "node_modules/vite/bin/vite.js").resolve()
    command = [sys.executable, "-c",
               f"from scripts.synapse_demo import run_demo_backend; run_demo_backend({args.backend_port})"]
    result = []
    with start_process(["node", str(vite), "--host", "127.0.0.1", "--port", str(args.frontend_port), "--strictPort"],
                       cwd="apps/dashboard") as frontend, sync_playwright() as playwright:
        wait_for_server(origin, frontend)
        browser = playwright.chromium.launch(executable_path=str(args.chrome), headless=True)
        try:
            for index in (1, 2, 3):
                if index != 3:
                    directory = root / f"database-{index}"
                    directory.mkdir(parents=True)
                    # Preparation runs in another interpreter so DB_PATH is imported per DB.
                    configure_demo(directory, use_model=True, absa_reply=True)
                    seeded = subprocess.check_output([sys.executable, "-c",
                        "import asyncio,json,os; from pathlib import Path; from scripts.synapse_demo import prepare_demo;"
                        "print(json.dumps(asyncio.run(prepare_demo(Path(os.environ['SYNAPSE_DASHBOARD_DB']).parent))))"
                    ], text=True)
                    accounts = json.loads(seeded)
                with (root / f"backend-{index}.log").open("x", encoding="utf-8") as log, start_process(command, log=log) as server:
                    wait_for_server(backend + "/health", server, timeout=120)
                    wait_for_server(origin + "/api/films", frontend, 401)
                    result.append(rehearsal(browser, origin, accounts, root / f"run-{index}", index, args.record and index == 1))
                    (root / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
                    print(f"Run {index} passed", flush=True)
        finally:
            browser.close()
    print(root / "results.json")


if __name__ == "__main__":
    main()
