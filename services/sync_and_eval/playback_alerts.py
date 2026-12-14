"""Collect public playback reports into reviewable film alerts."""

import json
import os

from services.ai_engine.text_utils import mask_pii


def playback_alert_settings() -> tuple[int, int] | None:
    if os.getenv("SYNAPSE_PLAYBACK_ALERTS") != "1":
        return None
    try:
        viewers = int(os.getenv("SYNAPSE_PLAYBACK_ALERT_VIEWERS", "3"))
        seconds = int(os.getenv("SYNAPSE_PLAYBACK_ALERT_SECONDS", "60"))
    except ValueError:
        return 3, 60
    return max(2, viewers), max(1, seconds)


async def refresh_playback_alert(db, film_id: str, now: str, threshold: int, window_seconds: int) -> None:
    rows = await (await db.execute(
        """
        SELECT m.message_id, m.user_id, m.created_at, s.opinions_json
        FROM comment_sentiment_analyses s JOIN messages m ON m.message_id=s.message_id
        WHERE s.film_id=? AND s.source='film_community' AND m.channel='film_community'
          AND m.moderation_status='visible' AND m.is_spoiler=0 AND s.content_version=m.content_version
          AND s.status='labeled' AND s.has_playback_issue=1
          AND julianday(m.created_at) BETWEEN julianday(?, ?) AND julianday(?)
        ORDER BY julianday(m.created_at) DESC, m.message_id
        """, (film_id, now, f"-{window_seconds} seconds", now),
    )).fetchall()
    viewers = set()
    evidence = []
    for row in rows:
        if row["user_id"] in viewers:
            continue
        viewers.add(row["user_id"])
        if len(evidence) >= 10:
            continue
        passage = next((str(op.get("evidence") or "") for op in json.loads(row["opinions_json"])
                        if op.get("aspect") == "playback" and op.get("sentiment") == "negative"), "")
        evidence.append({"message_id": row["message_id"], "event_time": row["created_at"],
                         "excerpt": mask_pii(passage)[:240]})
    active = await (await db.execute(
        "SELECT alert_id,viewer_count,evidence_json FROM film_playback_alerts WHERE film_id=? AND status='active'",
        (film_id,),
    )).fetchone()
    count = len(viewers)
    encoded = json.dumps(evidence, ensure_ascii=False)
    if count >= threshold and active is None:
        await db.execute(
            """INSERT INTO film_playback_alerts(film_id,status,opened_at,updated_at,viewer_count,evidence_json)
            VALUES (?,'active',?,?,?,?)""", (film_id, now, now, count, encoded),
        )
    elif active is not None and count < threshold:
        await db.execute(
            """UPDATE film_playback_alerts SET status='cleared',updated_at=?,cleared_at=?,viewer_count=?
            WHERE alert_id=?""", (now, now, count, active["alert_id"]),
        )
    elif active is not None and (count != active["viewer_count"] or encoded != active["evidence_json"]):
        await db.execute(
            "UPDATE film_playback_alerts SET updated_at=?,viewer_count=?,evidence_json=? WHERE alert_id=?",
            (now, count, encoded, active["alert_id"]),
        )
