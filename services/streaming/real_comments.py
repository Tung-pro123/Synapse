"""Collect lawful real Vietnamese film & streaming-app comments, build Gold batches & export Active Learning data."""

from __future__ import annotations

import argparse
from contextlib import closing
import csv
import hashlib
import json
import os
from pathlib import Path
import random
import sqlite3
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from services.ai_engine.llm_client import RotatingLLMClient, load_local_env

from .data_io import read_rows, write_rows
from .sentiment_absa import ASPECT_CLASSES, ASPECTS, FILM_ASPECTS, INTENTS, POLARITIES, score_predictions
from .sentiment_corpus import text_key
from .sentiment_pilot import canonical, read_comments
from .sentiment_router import (
    DEFAULT_GEMINI_MODEL,
    _load_visobert_checkpoint,
    query_teacher_llm,
)
from .sentiment_runtime import analyze_comment_absa, deterministic_absa
from .sentiment_absa import _predictions_from_raw_logits, collect_raw_logits

# Public VN App Store software IDs (Apple iTunes Customer Reviews RSS feed; no auth required).
DEFAULT_VN_STREAMING_APPS: dict[str, tuple[str, str]] = {
    "fpt_play": ("646297996", "FPT Play"),
    "vieon": ("1357819721", "VieON"),
    "tv360": ("1536071266", "TV360"),
    "galaxy_play": ("1064825671", "Galaxy Play"),
}


def _short_hash(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()[:12]


def _http_get_json(url: str, *, timeout: int = 15) -> dict[str, Any]:
    req = Request(url, headers={"User-Agent": "SynapseABSA/1.0", "Accept": "application/json"}, method="GET")
    with urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def fetch_appstore_reviews(
    app_id: str,
    *,
    app_name: str = "appstore",
    country: str = "vn",
    max_pages: int = 5,
    min_chars: int = 12,
    http_get_json=_http_get_json,
) -> list[dict[str, Any]]:
    """Fetch public streaming-app reviews from Apple's official iTunes RSS JSON feed (anonymized)."""
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    clean_app = str(app_name or app_id).strip()
    for page in range(1, max(1, min(10, int(max_pages))) + 1):
        url = (
            f"https://itunes.apple.com/{country}/rss/customerreviews/"
            f"page={page}/id={app_id}/sortBy=mostRecent/json"
        )
        try:
            payload = http_get_json(url, timeout=15)
        except (HTTPError, URLError, TimeoutError, ValueError):
            break
        entries = (payload.get("feed") or {}).get("entry") or []
        if isinstance(entries, dict):
            entries = [entries]
        added_on_page = 0
        for entry in entries:
            if not isinstance(entry, dict) or "content" not in entry:
                continue
            body = str((entry.get("content") or {}).get("label") or "").strip()
            title = str((entry.get("title") or {}).get("label") or "").strip()
            if title and title.casefold() not in body.casefold() and len(title) >= 4:
                text = f"{title}. {body}" if body else title
            else:
                text = body or title
            text = " ".join(text.split())
            if len(text) < min_chars:
                continue
            raw_id = str((entry.get("id") or {}).get("label") or _short_hash(text))
            rec_id = f"appstore:{app_id}:{raw_id}"
            if rec_id in seen_ids:
                continue
            seen_ids.add(rec_id)
            rating_raw = ((entry.get("im:rating") or {}).get("label")) or ""
            updated = ((entry.get("updated") or {}).get("label")) or ""
            rows.append({
                "id": rec_id,
                "source": "appstore_vn",
                "app": clean_app,
                "app_id": str(app_id),
                "rating": int(rating_raw) if str(rating_raw).isdigit() else None,
                "film_id": None,
                "text": text,
                "parent_id": None,
                "parent_text": "",
                "event_time": updated,
            })
            added_on_page += 1
        if added_on_page == 0:
            break
    return rows


def collect_vn_streaming_app_reviews(
    apps: dict[str, tuple[str, str]] | None = None,
    *,
    max_pages: int = 5,
    min_chars: int = 12,
    http_get_json=_http_get_json,
) -> list[dict[str, Any]]:
    """Collect deduplicated Vietnamese streaming-app reviews across FPT Play, VieON, TV360 & Galaxy Play."""
    targets = apps or DEFAULT_VN_STREAMING_APPS
    deduped: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for _, (app_id, app_name) in targets.items():
        for row in fetch_appstore_reviews(
            app_id,
            app_name=app_name,
            max_pages=max_pages,
            min_chars=min_chars,
            http_get_json=http_get_json,
        ):
            tk = text_key(row["text"])
            if tk in seen_keys:
                continue
            seen_keys.add(tk)
            deduped.append(row)
    return deduped


def import_store_reviews_csv(csv_path: Path, *, min_chars: int = 12) -> list[dict[str, Any]]:
    """Normalize Google Play / App Store CSV exports into Synapse review batch records."""
    rows: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        for idx, raw in enumerate(csv.DictReader(handle), 1):
            text = " ".join(str(raw.get("text") or raw.get("content") or raw.get("review") or "").split())
            if len(text) < min_chars:
                continue
            tk = text_key(text)
            if tk in seen_keys:
                continue
            seen_keys.add(tk)
            app_name = str(raw.get("app") or raw.get("app_name") or csv_path.stem).strip()
            rating_raw = str(raw.get("rating") or raw.get("score") or "").strip()
            rid = str(raw.get("id") or raw.get("reviewId") or f"storecsv:{csv_path.stem}:{idx}")
            rows.append({
                "id": rid,
                "source": "playstore_vn",
                "app": app_name,
                "rating": int(rating_raw) if rating_raw.isdigit() else None,
                "film_id": None,
                "text": text,
                "parent_id": None,
                "parent_text": "",
                "event_time": str(raw.get("at") or raw.get("created_at") or ""),
            })
    return rows


def fetch_youtube_comments(
    video_id: str,
    *,
    api_key: str | None = None,
    max_comments: int = 200,
    min_chars: int = 8,
    http_get_json=_http_get_json,
) -> list[dict[str, Any]]:
    """Fetch public YouTube commentThreads (and replies) via official YouTube Data API v3."""
    key = (api_key or os.getenv("YOUTUBE_API_KEY") or "").strip()
    if not key:
        raise ValueError(
            "Missing YOUTUBE_API_KEY. Set YOUTUBE_API_KEY in .env with a Google Cloud key "
            "that has YouTube Data API v3 enabled."
        )
    vid = str(video_id).strip()
    if "v=" in vid:
        vid = vid.split("v=", 1)[1].split("&", 1)[0]
    elif "youtu.be/" in vid:
        vid = vid.split("youtu.be/", 1)[1].split("?", 1)[0]

    rows: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    page_token: str | None = None
    while len(rows) < max_comments:
        params: dict[str, Any] = {
            "part": "snippet,replies",
            "videoId": vid,
            "maxResults": min(100, max(1, max_comments - len(rows))),
            "textFormat": "plainText",
            "order": "relevance",
            "key": key,
        }
        if page_token:
            params["pageToken"] = page_token
        url = f"https://www.googleapis.com/youtube/v3/commentThreads?{urlencode(params)}"
        try:
            data = http_get_json(url, timeout=15)
        except HTTPError as err:
            body = ""
            try:
                body = err.read().decode("utf-8", errors="ignore")[:240]
            except Exception:
                pass
            if err.code == 403:
                raise ValueError(
                    "YouTube Data API v3 returned HTTP 403 (API not enabled on this Google Cloud project "
                    f"or quota exceeded): {body}"
                ) from err
            raise ValueError(f"YouTube API HTTP {err.code}: {body}") from err

        for item in data.get("items") or []:
            top = (item.get("snippet") or {}).get("topLevelComment") or {}
            top_id = str(top.get("id") or "")
            top_snip = top.get("snippet") or {}
            top_text = " ".join(str(top_snip.get("textDisplay") or "").split())
            if top_id and len(top_text) >= min_chars:
                tk = text_key(top_text)
                if tk not in seen_keys:
                    seen_keys.add(tk)
                    rows.append({
                        "id": f"youtube:{vid}:{top_id}",
                        "source": "youtube_comment",
                        "video_id": vid,
                        "film_id": None,
                        "text": top_text,
                        "parent_id": None,
                        "parent_text": "",
                        "event_time": str(top_snip.get("publishedAt") or ""),
                    })
            for rep in (item.get("replies") or {}).get("comments") or []:
                if len(rows) >= max_comments:
                    break
                rep_id = str(rep.get("id") or "")
                rep_snip = rep.get("snippet") or {}
                rep_text = " ".join(str(rep_snip.get("textDisplay") or "").split())
                if rep_id and len(rep_text) >= min_chars:
                    rk = text_key(rep_text)
                    if rk not in seen_keys:
                        seen_keys.add(rk)
                        rows.append({
                            "id": f"youtube:{vid}:{rep_id}",
                            "source": "youtube_comment",
                            "video_id": vid,
                            "film_id": None,
                            "text": rep_text,
                            "parent_id": f"youtube:{vid}:{top_id}" if top_id else None,
                            "parent_text": top_text,
                            "event_time": str(rep_snip.get("publishedAt") or ""),
                        })
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return rows[:max_comments]


def _load_existing_text_keys(exclude_paths: tuple[Path, ...]) -> set[str]:
    blocked: set[str] = set()
    for path in exclude_paths:
        if not path.exists():
            continue
        for row in read_rows(path):
            txt = row.get("text") or (row.get("item") or {}).get("text") or ""
            if str(txt).strip():
                blocked.add(text_key(str(txt)))
    return blocked


def build_gold_batch(
    *,
    community_db: Path | None = None,
    archive_db: Path | None = None,
    extra_real_rows: list[dict[str, Any]] | None = None,
    exclude_paths: tuple[Path, ...] = (
        Path("tmp/sentiment-pilot/splits-v2/train.jsonl"),
        Path("tmp/sentiment-pilot/splits-v2/validation.jsonl"),
        Path("tmp/sentiment-pilot/splits-v2/test.jsonl"),
        Path("data/eval/sentiment_contrasts.csv"),
    ),
    limit: int = 150,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Assemble an unseen, de-duplicated batch of real Synapse + store/YouTube comments for human review."""
    blocked_keys = _load_existing_text_keys(exclude_paths)
    pools: list[list[dict[str, Any]]] = []

    if community_db and community_db.exists():
        try:
            pools.append(read_comments(community_db, True))
        except sqlite3.Error:
            pass
    if extra_real_rows:
        pools.append(list(extra_real_rows))
    if archive_db and archive_db.exists():
        try:
            pools.append(read_comments(archive_db, False))
        except sqlite3.Error:
            pass

    rng = random.Random(seed)
    selected: list[dict[str, Any]] = []
    seen = set(blocked_keys)
    # Allocate community first (all unseen), then split remainder cleanly between external real & BTC archive
    for idx, pool in enumerate(pools):
        rng.shuffle(pool)
        cap = limit if idx == 0 else max(1, (limit - len(selected)) // max(1, len(pools) - idx))
        if idx == len(pools) - 1:
            cap = limit - len(selected)
        added = 0
        for row in pool:
            txt = str(row.get("text") or "").strip()
            if not txt:
                continue
            tk = text_key(txt)
            if tk in seen:
                continue
            seen.add(tk)
            selected.append({
                "id": str(row["id"]),
                "source": str(row.get("source") or "real"),
                "film_id": row.get("film_id"),
                "parent_id": row.get("parent_id"),
                "parent_text": str(row.get("parent_text") or ""),
                "text": txt,
                "event_time": str(row.get("event_time") or ""),
                **({"app": row["app"], "rating": row.get("rating")} if row.get("app") else {}),
            })
            added += 1
            if len(selected) >= limit or added >= cap:
                break
        if len(selected) >= limit:
            break
    return selected


def draft_batch_with_teacher(
    batch_rows: list[dict[str, Any]],
    *,
    provider: str = "gemini",
    model: str | None = None,
    llm_client: RotatingLLMClient | None = None,
    sleep_ms: int = 200,
) -> list[dict[str, Any]]:
    """Generate machine_draft annotations matching review-sentiment.html JSON structure."""
    client = llm_client or RotatingLLMClient(
        provider=provider,
        model=model or (DEFAULT_GEMINI_MODEL if provider == "gemini" else None),
        timeout=25.0,
    )
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(batch_rows):
        res = query_teacher_llm(
            {
                "id": item["id"],
                "source": item.get("source", "real"),
                "text": item["text"],
                "parent_text": item.get("parent_text") or "",
            },
            provider=provider,
            model=model,
            llm_client=client,
        )
        rec: dict[str, Any] = {
            "id": item["id"],
            "item": item,
            "model": res.get("model") or client.model,
            "origin": "machine_draft",
            "elapsed_ms": int(round(float(res.get("latency_ms") or 0.0))),
        }
        if res.get("valid"):
            rec["annotation"] = {
                "status": "uncertain" if res.get("uncertain") else "labeled",
                "intents": [] if res.get("uncertain") else list(res.get("intents") or ["other"]),
                "opinions": list(res.get("opinions") or []),
            }
        else:
            rec["error"] = str(res.get("error") or "Invalid LLM output")
        out.append(rec)
        if sleep_ms > 0 and idx + 1 < len(batch_rows):
            import time
            time.sleep(sleep_ms / 1000.0)
    return out


def _records_from_human_reviews(review_rows: list[dict[str, Any]], *, agreed_only: bool = False) -> list[dict[str, Any]]:
    """Convert either reconcile() output OR single-reviewer export into canonical ABSA eval records."""
    records: list[dict[str, Any]] = []
    for row in review_rows:
        if "state" in row and "reviews" in row and "item" in row:
            state = row.get("state")
            if state not in {"agreed", "assisted_agreement"}:
                if agreed_only or state != "needs_review":
                    continue
            first_ann = next(iter((row.get("reviews") or {}).values()), None)
            if not isinstance(first_ann, dict):
                continue
            item = row["item"]
            ann = canonical(first_ann, item["text"])
            records.append({
                "id": str(item["id"]),
                "source": str(item.get("source") or "gold_human"),
                "text": str(item["text"]),
                "parent_text": str(item.get("parent_text") or ""),
                "aspect_labels": None,
                "annotation": ann,
                "label_origin": "human_agreed",
            })
        elif "item" in row and "annotation" in row and row.get("origin") != "machine_draft":
            item = row["item"]
            ann = canonical(row["annotation"], item["text"])
            records.append({
                "id": str(item["id"]),
                "source": str(item.get("source") or "gold_human"),
                "text": str(item["text"]),
                "parent_text": str(item.get("parent_text") or ""),
                "aspect_labels": None,
                "annotation": ann,
                "label_origin": "human_single",
            })
        elif "text" in row and "annotation" in row and row.get("label_origin") != "machine_draft":
            ann = canonical(row["annotation"], row["text"])
            records.append({
                "id": str(row["id"]),
                "source": str(row.get("source") or "gold_human"),
                "text": str(row["text"]),
                "parent_text": str(row.get("parent_text") or ""),
                "aspect_labels": None,
                "annotation": ann,
                "label_origin": str(row.get("label_origin") or "human_gold"),
            })
    return records


def evaluate_gold_set(
    gold_path: Path,
    *,
    model_dir: Path | None = None,
    agreed_only: bool = True,
    allow_llm: bool = False,
) -> dict[str, Any]:
    """Evaluate ViSoBERT (or hybrid) predictions against a human-verified Gold JSON/JSONL set."""
    gold_records = _records_from_human_reviews(read_rows(gold_path), agreed_only=agreed_only)
    if not gold_records:
        raise ValueError(f"No human-verified Gold records found in {gold_path}")

    preds: list[dict[str, Any]] = []
    if allow_llm or model_dir is None:
        for row in gold_records:
            res = analyze_comment_absa(
                row["text"],
                parent_text=row.get("parent_text") or "",
                comment_id=row["id"],
                source=row["source"],
                model_dir=model_dir,
                allow_llm=allow_llm,
            )
            preds.append(_runtime_res_to_pred(row["id"], res))
    else:
        model, tok, ckpt, dev = _load_visobert_checkpoint(model_dir)
        raw_a, raw_i, raw_u, _ = collect_raw_logits(model, tok, gold_records, device=dev)
        preds = _predictions_from_raw_logits(
            gold_records,
            raw_a,
            raw_i,
            raw_u,
            logit_bias=ckpt.get("logit_bias"),
            temperature=float(ckpt.get("temperature") or 1.0),
        )
    return score_predictions(gold_records, preds)


def _runtime_res_to_pred(rid: str, res: dict[str, Any]) -> dict[str, Any]:
    is_unc = res.get("status") == "uncertain"
    op_map = {op["aspect"]: op["sentiment"] for op in res.get("opinions") or []}
    aspects = {}
    for asp in ASPECTS:
        lbl = op_map.get(asp, "none") if not is_unc else "none"
        aspects[asp] = {
            "label": lbl,
            "confidence": float(res.get("confidence") or 0.9),
            "probs": {c: (0.9 if c == lbl else 0.0333) for c in ASPECT_CLASSES},
        }
    return {
        "id": rid,
        "aspects": aspects,
        "intents": [] if is_unc else list(res.get("intents") or []),
        "uncertain": is_unc,
        "uncertain_prob": 1.0 if is_unc else 0.0,
    }


def export_active_learning_from_db(
    db_path: Path,
    *,
    include_escalated: bool = True,
    include_human_verified: bool = True,
    only_disagreements_for_silver: bool = False,
    only_unconsumed: bool = False,
    min_silver_chars: int = 6,
    exclude_paths: tuple[Path, ...] = (
        Path("tmp/sentiment-pilot/splits-v2/test.jsonl"),
        Path("data/eval/sentiment_contrasts.csv"),
    ),
) -> list[dict[str, Any]]:
    """Export tiered Gold (human_verified) & Silver (gemini_silver) DB comments for ViSoBERT v3."""
    if not db_path.exists():
        return []
    blocked = _load_existing_text_keys(exclude_paths)
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        cols = {r[1] for r in db.execute("PRAGMA table_info(comment_sentiment_analyses)").fetchall()}
        msg_cols = {r[1] for r in db.execute("PRAGMA table_info(messages)").fetchall()}
        if not cols or not msg_cols:
            return []
        hv_expr = "COALESCE(s.human_verified, 0)" if "human_verified" in cols else "0"
        init_rt_expr = "COALESCE(s.initial_routing, '')" if "initial_routing" in cols else "''"
        rscore_expr = "s.router_score" if "router_score" in cols else "NULL"
        disagree_expr = "COALESCE(s.disagreement, 0)" if "disagreement" in cols else "0"
        consumed_expr = "s.consumed_by_run_id" if "consumed_by_run_id" in cols else "NULL"
        conv_expr = "COALESCE(m.conversation_id, '')" if "conversation_id" in msg_cols else "''"
        mod_filter = (
            "AND COALESCE(m.moderation_status, 'visible') != 'removed'"
            if "moderation_status" in msg_cols
            else ""
        )
        ver_filter = (
            "AND COALESCE(s.content_version, 1) = COALESCE(m.content_version, 1)"
            if ("content_version" in cols and "content_version" in msg_cols)
            else ""
        )
        unconsumed_filter = (
            "AND s.consumed_by_run_id IS NULL"
            if (only_unconsumed and "consumed_by_run_id" in cols)
            else ""
        )
        rows = db.execute(
            f"""
            SELECT s.message_id, s.source, s.film_id, s.parent_id, s.parent_text,
                   s.status, s.routing, s.intents_json, s.opinions_json, s.confidence,
                   {hv_expr} AS human_verified, {init_rt_expr} AS initial_routing,
                   {rscore_expr} AS router_score, {disagree_expr} AS disagreement,
                   {consumed_expr} AS consumed_by_run_id, {conv_expr} AS conversation_id,
                   s.updated_at, {'s.content_version' if 'content_version' in cols else '1'} AS content_version, m.raw_text
            FROM comment_sentiment_analyses s
            JOIN messages m ON m.message_id = s.message_id
            WHERE s.source NOT IN ('film_support', 'human_support_reply')
              AND s.status IN ('labeled', 'uncertain')
              AND m.raw_text != ''
              {mod_filter}
              {ver_filter}
              {unconsumed_filter}
            ORDER BY {hv_expr} DESC, s.updated_at DESC
            """
        ).fetchall()

    for r in rows:
        hv = bool(r["human_verified"])
        routing = str(r["routing"] or "")
        initial_routing = str(r["initial_routing"] or "")
        disagreement = bool(r["disagreement"])
        is_escalated = routing in {"escalated_selective", "escalated_routellm"}
        if not ((hv and include_human_verified) or (is_escalated and include_escalated)):
            continue
        text = str(r["raw_text"] or "").strip()
        parent_text = str(r["parent_text"] or "")
        if not text:
            continue
        if not hv:
            if len(text) < min_silver_chars and not parent_text.strip():
                continue
            if only_disagreements_for_silver and not disagreement:
                continue
        tk = text_key(text)
        context_key = (tk, text_key(parent_text))
        if tk in blocked or context_key in seen:
            continue
        try:
            ann = canonical(
                {
                    "status": str(r["status"]),
                    "intents": json.loads(r["intents_json"] or "[]"),
                    "opinions": json.loads(r["opinions_json"] or "[]"),
                },
                text,
            )
        except ValueError:
            continue
        seen.add(context_key)
        digest = _short_hash(f"{r['message_id']}:{text}")
        quality_tier = "gold" if hv else "silver"
        label_origin = "human_verified" if hv else "gemini_silver"
        sample_weight = 1.0 if hv else 0.35
        conv_id = str(r["conversation_id"] or "").strip() or None
        records.append({
            "id": f"active:{r['message_id']}:{digest}",
            "source": "active_learning",
            "upstream_message_id": str(r["message_id"]),
            "conversation_id": conv_id,
            "origin_routing": routing,
            "initial_routing": initial_routing or routing,
            "router_score": float(r["router_score"]) if r["router_score"] is not None else None,
            "disagreement": disagreement,
            "content_version": int(r["content_version"] or 1),
            "label_updated_at": r["updated_at"],
            "consumed_by_run_id": r["consumed_by_run_id"],
            "film_id": r["film_id"],
            "text": text,
            "parent_id": r["parent_id"],
            "parent_text": parent_text,
            "annotation": ann,
            "label_origin": label_origin,
            "quality_tier": quality_tier,
            "sample_weight": sample_weight,
            "family": f"active:{digest}",
            "derived_from": None,
        })
    return records


def export_router_feedback_pairs_from_db(
    db_path: Path,
    *,
    exclude_paths: tuple[Path, ...] = (
        Path("tmp/sentiment-pilot/splits-v2/test.jsonl"),
        Path("data/eval/sentiment_contrasts.csv"),
    ),
) -> list[dict[str, Any]]:
    """Export paired (text, local_pred, teacher_pred, gold_annotation) rows from SQLite for RouteLLM v3."""
    if not db_path.exists():
        return []
    blocked = _load_existing_text_keys(exclude_paths)
    seen: set[str] = set(blocked)
    pairs: list[dict[str, Any]] = []
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        cols = {r[1] for r in db.execute("PRAGMA table_info(comment_sentiment_analyses)").fetchall()}
        msg_cols = {r[1] for r in db.execute("PRAGMA table_info(messages)").fetchall()}
        if "local_pred_json" not in cols or not msg_cols:
            return []
        mod_filter = (
            "AND COALESCE(m.moderation_status, 'visible') != 'removed'"
            if "moderation_status" in msg_cols
            else ""
        )
        ver_filter = (
            "AND COALESCE(s.content_version, 1) = COALESCE(m.content_version, 1)"
            if ("content_version" in cols and "content_version" in msg_cols)
            else ""
        )
        conv_expr = "COALESCE(m.conversation_id, '')" if "conversation_id" in msg_cols else "''"
        rows = db.execute(
            f"""
            SELECT s.message_id, s.source, s.film_id, s.parent_id, s.parent_text,
                   s.status, s.routing, s.initial_routing, s.router_score,
                   s.intents_json, s.opinions_json, s.human_verified,
                   s.local_pred_json, s.teacher_pred_json, s.disagreement,
                   {conv_expr} AS conversation_id, m.raw_text
            FROM comment_sentiment_analyses s
            JOIN messages m ON m.message_id = s.message_id
            WHERE s.source NOT IN ('film_support', 'human_support_reply')
              AND s.status IN ('labeled', 'uncertain')
              AND s.local_pred_json IS NOT NULL
              AND (COALESCE(s.human_verified, 0) = 1 OR s.teacher_pred_json IS NOT NULL)
              AND m.raw_text != ''
              {mod_filter}
              {ver_filter}
            ORDER BY COALESCE(s.human_verified, 0) DESC, s.updated_at DESC
            """
        ).fetchall()

    for r in rows:
        text = str(r["raw_text"] or "").strip()
        if not text:
            continue
        tk = text_key(text)
        if tk in seen:
            continue
        try:
            local_pred = json.loads(r["local_pred_json"])
            teacher_pred = json.loads(r["teacher_pred_json"]) if r["teacher_pred_json"] else None
            gold_ann = canonical(
                {
                    "status": str(r["status"]),
                    "intents": json.loads(r["intents_json"] or "[]"),
                    "opinions": json.loads(r["opinions_json"] or "[]"),
                },
                text,
            )
        except (ValueError, TypeError, json.JSONDecodeError):
            continue
        if not isinstance(local_pred, dict) or "aspects" not in local_pred:
            continue
        hv = bool(r["human_verified"])
        seen.add(tk)
        digest = _short_hash(f"{r['message_id']}:{text}")
        pairs.append({
            "id": f"routerfb:{r['message_id']}:{digest}",
            "upstream_message_id": str(r["message_id"]),
            "conversation_id": str(r["conversation_id"] or "").strip() or None,
            "source": "active_learning",
            "film_id": r["film_id"],
            "text": text,
            "parent_id": r["parent_id"],
            "parent_text": str(r["parent_text"] or ""),
            "annotation": gold_ann,
            "local_pred": local_pred,
            "teacher_pred": teacher_pred,
            "initial_routing": str(r["initial_routing"] or r["routing"] or ""),
            "router_score": float(r["router_score"]) if r["router_score"] is not None else None,
            "disagreement": bool(r["disagreement"]),
            "human_verified": hv,
            "force_positive_route": bool(hv and teacher_pred is None),
            "sample_weight": 2.5 if hv else 1.0,
        })
    return pairs


def main() -> None:
    load_local_env()
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="cmd", required=True)

    app_p = subs.add_parser("appstore", help="Collect VN streaming-app reviews from Apple App Store RSS")
    app_p.add_argument("--max-pages", type=int, default=4)
    app_p.add_argument("--min-chars", type=int, default=12)
    app_p.add_argument("--out", type=Path, required=True)

    yt_p = subs.add_parser("youtube", help="Collect public YouTube comments via YouTube Data API v3")
    yt_p.add_argument("--video-id", required=True)
    yt_p.add_argument("--api-key", default=None)
    yt_p.add_argument("--max-comments", type=int, default=100)
    yt_p.add_argument("--out", type=Path, required=True)

    gold_p = subs.add_parser("gold-batch", help="Build & optionally Gemini-draft an unseen Gold review batch")
    gold_p.add_argument("--community-db", type=Path, default=Path("tmp/react-dashboard.sqlite3"))
    gold_p.add_argument("--archive-db", type=Path, default=Path("tmp/track2-events.sqlite3"))
    gold_p.add_argument("--appstore-pages", type=int, default=4)
    gold_p.add_argument("--csv-store", type=Path, default=None)
    gold_p.add_argument("--limit", type=int, default=150)
    gold_p.add_argument("--seed", type=int, default=42)
    gold_p.add_argument("--out-batch", type=Path, required=True)
    gold_p.add_argument("--out-draft", type=Path, default=None)
    gold_p.add_argument("--draft-provider", default="gemini")
    gold_p.add_argument("--sleep-ms", type=int, default=200)

    geval_p = subs.add_parser("gold-eval", help="Evaluate model against human-reviewed Gold JSON/JSONL")
    geval_p.add_argument("--gold", type=Path, required=True)
    geval_p.add_argument("--model-dir", type=Path, default=Path("tmp/sentiment-models/visobert-absa-v2"))
    geval_p.add_argument("--allow-single-reviewer", action="store_true")
    geval_p.add_argument("--allow-llm", action="store_true")

    act_p = subs.add_parser("active-export", help="Export tiered Gold/Silver DB comments for ViSoBERT retraining")
    act_p.add_argument("--db", type=Path, default=Path("tmp/react-dashboard.sqlite3"))
    act_p.add_argument("--only-disagreements-silver", action="store_true")
    act_p.add_argument("--only-unconsumed", action="store_true")
    act_p.add_argument("--out", type=Path, required=True)

    rfb_p = subs.add_parser("router-export", help="Export paired local/teacher/gold feedback for RouteLLM retraining")
    rfb_p.add_argument("--db", type=Path, default=Path("tmp/react-dashboard.sqlite3"))
    rfb_p.add_argument("--out", type=Path, required=True)

    args = parser.parse_args()
    if args.cmd == "appstore":
        rows = collect_vn_streaming_app_reviews(max_pages=args.max_pages, min_chars=args.min_chars)
        write_rows(args.out, rows)
        print(json.dumps({"collected": len(rows), "out": str(args.out)}, ensure_ascii=False))
    elif args.cmd == "youtube":
        rows = fetch_youtube_comments(args.video_id, api_key=args.api_key, max_comments=args.max_comments)
        write_rows(args.out, rows)
        print(json.dumps({"collected": len(rows), "out": str(args.out)}, ensure_ascii=False))
    elif args.cmd == "gold-batch":
        extra_rows: list[dict[str, Any]] = []
        if args.appstore_pages > 0:
            extra_rows.extend(collect_vn_streaming_app_reviews(max_pages=args.appstore_pages))
        if args.csv_store and args.csv_store.exists():
            extra_rows.extend(import_store_reviews_csv(args.csv_store))
        batch = build_gold_batch(
            community_db=args.community_db,
            archive_db=args.archive_db,
            extra_real_rows=extra_rows,
            limit=args.limit,
            seed=args.seed,
        )
        write_rows(args.out_batch, batch)
        summary: dict[str, Any] = {"batch": len(batch), "out_batch": str(args.out_batch)}
        if args.out_draft:
            drafts = draft_batch_with_teacher(batch, provider=args.draft_provider, sleep_ms=args.sleep_ms)
            write_rows(args.out_draft, drafts)
            summary["draft_valid"] = sum(1 for d in drafts if "annotation" in d)
            summary["draft_invalid"] = sum(1 for d in drafts if "error" in d)
            summary["out_draft"] = str(args.out_draft)
        print(json.dumps(summary, ensure_ascii=False))
    elif args.cmd == "gold-eval":
        report = evaluate_gold_set(
            args.gold,
            model_dir=args.model_dir,
            agreed_only=not args.allow_single_reviewer,
            allow_llm=args.allow_llm,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.cmd == "active-export":
        rows = export_active_learning_from_db(
            args.db,
            only_disagreements_for_silver=args.only_disagreements_silver,
            only_unconsumed=args.only_unconsumed,
        )
        write_rows(args.out, rows)
        print(json.dumps({
            "exported": len(rows),
            "gold": sum(1 for r in rows if r.get("quality_tier") == "gold"),
            "silver": sum(1 for r in rows if r.get("quality_tier") == "silver"),
            "out": str(args.out),
        }, ensure_ascii=False))
    elif args.cmd == "router-export":
        rows = export_router_feedback_pairs_from_db(args.db)
        write_rows(args.out, rows)
        print(json.dumps({"exported": len(rows), "out": str(args.out)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
