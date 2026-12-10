"""Traffic simulator for Synapse Dashboard (synthetic burst and CSV/JSON replay)."""

import argparse
import asyncio
import csv
import json
import os
from pathlib import Path
import random
from typing import Any
import uuid

import httpx

DEFAULT_API_URL = "http://127.0.0.1:8000/mock/event"

REPLY_SAMPLES = [
    "đơn #12345 giao chưa shop ơi, 3 ngày rồi",
    "cho mình hỏi phí ship về Hà Nội bao nhiêu ạ?",
    "sản phẩm này có bảo hành ko ạ",
    "ok shop, mình nhận được hàng rồi nha",
]

IGNORE_SAMPLES = [
    "hihi",
    "😡😡😡",
    "https://link-spam.com/buy-now",
    "1",
    ".",
]

ESCALATE_SAMPLES = [
    "TÔI RẤT TỨC GIẬN, ĐỒ LỪA ĐẢO, TRẢ TIỀN ĐÂY 😡😡😡",
    "hàng bị vỡ nát hết rồi, làm ăn kiểu gì vậy hả shop",
    "số điện thoại của tôi là 0987654321, gọi lại ngay cho tôi",
    "tôi sẽ kiện shop lên công an vì tội bán hàng giả",
]


def build_synthetic_payload() -> dict[str, Any]:
    """Generate one synthetic event payload matching MockEventPayload."""
    roll = random.random()
    channel = random.choice(["facebook_comment", "zalo", "tiktok"])
    msg_id = f"msg_{uuid.uuid4().hex[:8]}"

    if roll < 0.60:
        text = random.choice(REPLY_SAMPLES)
        return {
            "message_id": msg_id,
            "channel": channel,
            "text": text,
            "action": "reply",
            "intent": "order_status_inquiry",
            "sentiment": "neutral",
            "confidence": round(random.uniform(0.85, 0.99), 2),
            "reply_text": f"Dạ em đã kiểm tra thông tin cho câu hỏi: '{text[:30]}...' ạ.",
            "rag_sources": ["policy_shipping_v1.md"],
            "guardrail_passed": True,
            "retry_count": 0,
            "latency_ms": random.randint(180, 950),
            "delivery_status": "sent",
        }

    if roll < 0.80:
        text = random.choice(ESCALATE_SAMPLES)
        return {
            "message_id": msg_id,
            "channel": channel,
            "text": text,
            "action": "escalate",
            "intent": "complaint_refund",
            "sentiment": "negative",
            "confidence": round(random.uniform(0.55, 0.88), 2),
            "reply_text": "",
            "rag_sources": ["policy_refund_v2.md"],
            "guardrail_passed": False,
            "retry_count": 0,
            "latency_ms": random.randint(250, 1200),
            "escalation_reason": "Khách hàng giận dữ / yêu cầu hoàn tiền hoặc chứa PII nhạy cảm",
        }

    if roll < 0.90:
        text = random.choice(IGNORE_SAMPLES)
        return {
            "message_id": msg_id,
            "channel": channel,
            "text": text,
            "action": "ignore",
            "intent": "spam_or_noise",
            "sentiment": "neutral",
            "confidence": round(random.uniform(0.90, 0.99), 2),
            "reply_text": "",
            "rag_sources": [],
            "guardrail_passed": True,
            "retry_count": 0,
            "latency_ms": random.randint(15, 60),
        }

    # 10% simulated network failure -> DLQ
    return {
        "message_id": msg_id,
        "channel": channel,
        "text": "Đơn #99881 cần hỗ trợ gấp nhưng mạng API đang chập chờn",
        "action": "reply",
        "intent": "order_status_inquiry",
        "sentiment": "neutral",
        "confidence": 0.92,
        "reply_text": "Dạ bên em đang kiểm tra đơn #99881 cho anh/chị ạ.",
        "rag_sources": ["policy_shipping_v1.md"],
        "guardrail_passed": True,
        "retry_count": 3,
        "latency_ms": random.randint(900, 2500),
        "delivery_status": "dlq",
        "last_error": "Network Timeout / Connection Refused",
    }


def load_replay_rows(file_path: Path) -> list[dict[str, Any]]:
    """Load rows from a CSV or JSON file for replay mode."""
    if file_path.suffix.lower() == ".json":
        data = json.loads(file_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else [data]

    with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


async def send_event(
    client: httpx.AsyncClient,
    api_url: str,
    payload: dict[str, Any],
    semaphore: asyncio.Semaphore,
    stats: dict[str, int],
) -> None:
    """Send a single event bounded by concurrency semaphore."""
    async with semaphore:
        try:
            token = os.getenv("SYNAPSE_INGEST_TOKEN")
            headers = {"Authorization": f"Bearer {token}"} if token else None
            response = await client.post(api_url, json=payload, timeout=10.0, headers=headers)
            if response.status_code == 200:
                stats["ok"] += 1
            else:
                stats["err"] += 1
                print(f"[ERR {response.status_code}] {response.text[:120]}")
        except Exception as exc:
            stats["err"] += 1
            print(f"[EXC] {exc}")


async def run_simulation(
    total: int,
    rps: int,
    api_url: str,
    mode: str,
    file_path: Path | None,
) -> None:
    """Run synthetic or replay load generation at target requests per second."""
    replay_rows = load_replay_rows(file_path) if (mode == "replay" and file_path) else []
    if mode == "replay" and not replay_rows:
        raise ValueError("Replay mode requires a non-empty --file CSV/JSON.")

    semaphore = asyncio.Semaphore(max(rps * 2, 20))
    stats = {"ok": 0, "err": 0}
    print(f"Starting simulation: mode={mode}, total={total}, rps={rps}, target={api_url}")

    async with httpx.AsyncClient() as client:
        for batch_start in range(0, total, rps):
            batch_size = min(rps, total - batch_start)
            tasks = []
            for offset in range(batch_size):
                if mode == "replay":
                    row = replay_rows[(batch_start + offset) % len(replay_rows)]
                    payload = {
                        "message_id": row.get("message_id") or f"msg_{uuid.uuid4().hex[:8]}",
                        "channel": row.get("channel") or "facebook_comment",
                        "text": row.get("text") or row.get("raw_text") or "",
                        "action": row.get("action") or "reply",
                        "intent": row.get("intent") or "general_inquiry",
                        "sentiment": row.get("sentiment") or "neutral",
                        "reply_text": row.get("reply_text") or "",
                    }
                else:
                    payload = build_synthetic_payload()
                tasks.append(send_event(client, api_url, payload, semaphore, stats))

            await asyncio.gather(*tasks)
            if batch_start + batch_size < total:
                await asyncio.sleep(1.0)

    print(f"Simulation complete: ok={stats['ok']}, err={stats['err']}")


def main() -> None:
    """Parse CLI arguments and execute the simulation."""
    parser = argparse.ArgumentParser(description="Synapse Traffic Simulator")
    parser.add_argument("--total", type=int, default=50, help="Total events to send")
    parser.add_argument("--rps", type=int, default=10, help="Requests per second")
    parser.add_argument("--mode", choices=["synthetic", "replay"], default="synthetic")
    parser.add_argument("--file", type=Path, default=None, help="CSV/JSON file for replay mode")
    parser.add_argument("--url", type=str, default=DEFAULT_API_URL, help="Target endpoint URL")
    args = parser.parse_args()

    asyncio.run(run_simulation(args.total, args.rps, args.url, args.mode, args.file))


if __name__ == "__main__":
    main()
