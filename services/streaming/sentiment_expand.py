"""Curated, leak-guarded BTC event extraction for Synapse sentiment corpus v2."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from typing import Any

from .data_io import read_rows, write_rows
from .sentiment_corpus import text_key
from .sentiment_pilot import canonical

DEFAULT_SQLITE = Path("tmp/track2-kafka-8768.sqlite3")
DEFAULT_CORPUS_V1 = Path("tmp/sentiment-pilot/corpus-v1.jsonl")
DEFAULT_FILMS_KB = Path("data/knowledge_base/films.json")
DEFAULT_OUT = Path("tmp/sentiment-pilot/btc-expand-v2.jsonl")

_PREFIX_RE = re.compile(
    r"^(?:@\w+\s*|ad\s*(?:oi|xem giup minh voi|cho hoi)[,!.\s]*|cho minh gop mot y nhe[,!.\s]*)+",
    re.IGNORECASE,
)


def strip_vietnamese_accents(text: str) -> str:
    """Fold Vietnamese diacritics (including đ/Đ) for template deduplication."""
    mapped = unicodedata.normalize("NFKC", str(text or "")).replace("đ", "d").replace("Đ", "D")
    return "".join(ch for ch in unicodedata.normalize("NFD", mapped) if unicodedata.category(ch) != "Mn")


def load_film_titles(films_kb_path: Path | None = None) -> list[str]:
    """Load accent-folded film titles sorted longest-first for skeleton normalization."""
    path = films_kb_path or DEFAULT_FILMS_KB
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload if isinstance(payload, list) else payload.get("films", payload.get("items", []))
    titles: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        for key in ("title", "film_name", "name"):
            val = item.get(key)
            if val:
                cleaned = " ".join(strip_vietnamese_accents(str(val)).casefold().split())
                if len(cleaned) > 3:
                    titles.add(cleaned)
    return sorted(titles, key=len, reverse=True)


def btc_core_skeleton(text: str, film_titles: list[str] | None = None, film_title: str | None = None) -> str:
    """Reduce a BTC comment to its structural template so variants group atomically."""
    t = " ".join(strip_vietnamese_accents(str(text or "")).casefold().split())
    t = _PREFIX_RE.sub("", t).strip()
    if film_title:
        ft = " ".join(strip_vietnamese_accents(str(film_title)).casefold().split())
        if len(ft) > 2:
            t = t.replace(ft, "<FILM>")
    for title in film_titles or ():
        if title in t:
            t = t.replace(title, "<FILM>")
    t = re.sub(r"\b(tv|laptop|dien thoai|may tinh bang|tablet|pc|ios|android)\b", "<DEV>", t)
    t = re.sub(r"\btap\s*\d+\b", "tap <N>", t)
    t = re.sub(
        r"\b(v502|e103|thu20|cine|plus|premium|free)\b",
        lambda m: f"<{m.group(1).upper()}>",
        t,
    )
    t = re.sub(r"[^\w<> ]+", "", t)
    return " ".join(t.split()).strip()


def btc_family_id(core_skeleton: str) -> str:
    """Stable atomic family identifier for a normalized BTC template."""
    digest = hashlib.sha256(core_skeleton.encode("utf-8")).hexdigest()[:12]
    return f"btc_core:{digest}"


def _extract_verbatim_evidence(text: str, candidates: list[str], *, fallback_full: bool = True) -> str:
    """Return the shortest matching case-exact slice of text from candidates."""
    lower_text = text.casefold()
    for cand in candidates:
        pos = lower_text.find(cand.casefold())
        if pos >= 0:
            end = pos + len(cand)
            snippet = text[pos:end]
            if snippet.strip() and text.count(snippet) == 1:
                return snippet
            extra = min(len(text), end + 12)
            snippet = text[pos:extra].strip()
            if snippet and text.count(snippet) == 1:
                return snippet
    stripped = text.strip()
    return stripped if fallback_full else ""


def make_opinion(text: str, aspect: str, sentiment: str, evidence: str) -> dict[str, Any]:
    """Build a canonical opinion dict with exact character offsets in text."""
    start = text.find(evidence)
    if start < 0:
        raise ValueError(f"Evidence {evidence!r} not found in {text!r}")
    end = start + len(evidence)
    return {
        "aspect": aspect,
        "sentiment": sentiment,
        "start": start,
        "end": end,
        "evidence": evidence,
    }


def _label_btc_event(text: str, core: str, topic: str | None) -> dict[str, Any]:
    """Deterministically map a known BTC operational template to Synapse canonical annotation."""
    # Ambiguous follow-up without parent context
    if core in {"cai do thi sao nhi", "vay con cai kia thi the nao a"}:
        return {"status": "uncertain", "intents": [], "opinions": []}

    # Recovery from playback error -> positive playback ONLY (not overall film)
    if core.startswith("cam on ho tro nha mo lai") and "het loi <V502>" in core:
        ev = _extract_verbatim_evidence(text, ["đã hết lỗi V502", "da het loi V502", "mở lại", "mo lai"])
        return {
            "status": "labeled",
            "intents": ["opinion"],
            "opinions": [make_opinion(text, "playback", "positive", ev)],
        }
    if core.startswith("minh thu phat lai sau loi <V502>") and "xem duoc" in core:
        ev = _extract_verbatim_evidence(text, ["phát lại", "xem được"])
        return {
            "status": "labeled",
            "intents": ["opinion"],
            "opinions": [make_opinion(text, "playback", "positive", ev)],
        }

    # Persistent playback errors
    if (
        "van thay loi <V502>" in core
        or "thi hien <V502>" in core
        or "loi <V502> ha ad" in core
        or core in {
            "hinh bi dung nhung tieng van chay",
            "xem phim bi lagggg chan that",
            "tap moi mo khong duoc du da toi gio",
            "sao khong thay nut phat tap <N> nhi",
            "sao chua thay tap <N> ad oi",
        }
        or core.startswith("bao <E103>")
    ):
        is_q = "?" in text or any(q in core for q in ("ha ad", "khong", "sao ", "nhi"))
        intents = ["opinion", "question"] if is_q else ["opinion"]
        ev = _extract_verbatim_evidence(
            text,
            [
                "vẫn thấy lỗi V502",
                "thì hiện V502, bực ghê",
                "Màn hình cứ xoay vòng",
                "Man hinh cu xoay vong",
                "Báo E103 dù đã mua gói",
                "Bao E103 du da mua goi",
                "Hình bị đứng nhưng tiếng vẫn chạy",
                "Hinh bi dung nhung tieng van chay",
                "Tập mới mở không được dù đã tới giờ",
                "Tap moi mo khong duoc du da toi gio",
                "không thấy nút phát",
                "chưa thấy tập",
                "lagggg, chán thật",
            ],
        )
        return {
            "status": "labeled",
            "intents": intents,
            "opinions": [make_opinion(text, "playback", "negative", ev)],
        }

    # Film / aspect praise & complaints from feedback or positive spoiler
    if core == "tap nay hay vai luonnn":
        ev = _extract_verbatim_evidence(text, ["Tập này hay vãi luônnn", "Tap nay hay vai luonnn"])
        return {
            "status": "labeled",
            "intents": ["opinion"],
            "opinions": [make_opinion(text, "overall", "positive", ev)],
        }
    if core == "plot twist tap cuoi dung la dinh":
        ev = _extract_verbatim_evidence(text, ["Plot twist tập cuối đúng là đỉnh"])
        return {
            "status": "labeled",
            "intents": ["opinion"],
            "opinions": [make_opinion(text, "plot", "positive", ev)],
        }
    if core == "doan ket hoi hut hang":
        ev = _extract_verbatim_evidence(text, ["Đoạn kết hơi hụt hẫng", "Doan ket hoi hut hang"])
        return {
            "status": "labeled",
            "intents": ["opinion"],
            "opinions": [make_opinion(text, "plot", "negative", ev)],
        }
    if core == "dien vien dien rat tot 5 sao":
        ev = _extract_verbatim_evidence(text, ["Diễn viên diễn rất tốt, 5 sao"])
        return {
            "status": "labeled",
            "intents": ["opinion"],
            "opinions": [make_opinion(text, "acting", "positive", ev)],
        }
    if core in {"doan nhac cuoi <FILM> hay qua minh nghe lai may lan", "nhac phim dep qua"}:
        ev = _extract_verbatim_evidence(text, ["hay quá, mình nghe lại mấy lần", "Nhạc phim đẹp quá", "Nhac phim dep qua"])
        return {
            "status": "labeled",
            "intents": ["opinion"],
            "opinions": [make_opinion(text, "music", "positive", ev)],
        }
    if core == "minh rat thich anh sang trong cac canh toi cua <FILM>":
        ev = _extract_verbatim_evidence(text, ["rất thích ánh sáng trong các cảnh tối"])
        return {
            "status": "labeled",
            "intents": ["opinion"],
            "opinions": [make_opinion(text, "visual", "positive", ev)],
        }

    # Schedule questions (explicit episode/part release timing)
    if topic in {"release_schedule", "episode_availability"} or any(
        k in core for k in ("bao gio co phan 2", "lich phat", "lich chieu", "tap <N> dau", "theo lich thi khi nao", "tap tiep theo chieu", "lich dung la")
    ):
        is_schedule = topic in {"release_schedule", "episode_availability"} or "phan 2" in core or "tap" in core
        if "bai cu ghi thu 6" in core or "bai nay bao thu 6" in core:
            return {"status": "labeled", "intents": ["schedule_question"], "opinions": []}
        return {
            "status": "labeled",
            "intents": ["schedule_question"] if is_schedule else ["question"],
            "opinions": [],
        }

    # Pure operational questions (pricing, subscription tiers, payment methods, spoilers, legal, tech Q)
    is_question = "?" in text or any(
        token in core
        for token in (
            "bao nhieu",
            "bn tien",
            "goi nao",
            "goi gi",
            "the loai gi",
            "phu de",
            "thuyet minh",
            "duoc khong",
            "duoc ko",
            "duoc chu",
            "lam sao",
            "lien he ai",
            "con dung duoc",
            "con hieu luc",
            "tai sao",
            "co ma giam gia",
            "co thanh toan",
            "co mua khong",
            "da mua goi",
            "sao gia goi",
            "xin ban quyen",
            "vi pham ban quyen",
            "co xem duoc",
        )
    )
    if is_question:
        return {"status": "labeled", "intents": ["question"], "opinions": []}

    return {"status": "labeled", "intents": ["other"], "opinions": []}


def _surface_signature(text: str, film_titles: list[str], film_title: str | None = None) -> tuple[bool, str, str]:
    """Differentiate meaningful surface forms (accented/unaccented, prefix, device) ignoring only film swaps."""
    has_accents = strip_vietnamese_accents(text) != text
    t = " ".join(str(text).casefold().split())
    prefix = "bare"
    if t.startswith("@"):
        prefix = "mention"
    elif t.startswith("ad xem giúp") or t.startswith("ad xem giup"):
        prefix = "ad_help"
    elif t.startswith("ad ơi") or t.startswith("ad oi"):
        prefix = "ad_oi"
    elif t.startswith("cho mình góp"):
        prefix = "polite"
    # Mask film names so different films with exact same wording collapse
    masked = " ".join(strip_vietnamese_accents(str(text)).casefold().split())
    if film_title:
        ft = " ".join(strip_vietnamese_accents(str(film_title)).casefold().split())
        if len(ft) > 2:
            masked = masked.replace(ft, "<FILM>")
    for title in film_titles:
        if title in masked:
            masked = masked.replace(title, "<FILM>")
    has_question_mark = "?" if "?" in text else "."
    return (has_accents, prefix, f"{has_question_mark}:{len(masked) // 16}")


def extract_btc_expansion(
    *,
    sqlite_path: Path = DEFAULT_SQLITE,
    corpus_v1_path: Path = DEFAULT_CORPUS_V1,
    films_kb_path: Path = DEFAULT_FILMS_KB,
    max_per_core: int = 3,
    include_unseen_variants_of_v1_cores: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Extract clean, deduplicated, unseen-core BTC comments for corpus v2."""
    film_titles = load_film_titles(films_kb_path)
    c1_rows = read_rows(corpus_v1_path) if corpus_v1_path.exists() else []
    c1_text_keys = {str(r.get("text_key") or text_key(r["text"])) for r in c1_rows}
    c1_btc_cores = {
        btc_core_skeleton(r["text"], film_titles)
        for r in c1_rows
        if r.get("source") == "btc_synthetic"
    }

    conn = sqlite3.connect(str(sqlite_path))
    events_by_id: dict[str, dict[str, Any]] = {}
    text_by_msg_id: dict[str, str] = {}
    try:
        for (raw_env,) in conn.execute("SELECT envelope FROM track_events").fetchall():
            try:
                env = json.loads(raw_env)
            except Exception:
                continue
            if env.get("pipeline_stage") and env.get("pipeline_stage") != "ANALYZED_ONLY":
                continue
            payload = env.get("payload") or env
            text = str(payload.get("text") or payload.get("content") or payload.get("message") or "").strip()
            mid = str(payload.get("message_id") or env.get("business_event_id") or env.get("event_id") or "").strip()
            if not text or not mid:
                continue
            text_by_msg_id.setdefault(mid, text)
            if mid in events_by_id:
                continue
            events_by_id[mid] = {
                "mid": mid,
                "text": text,
                "film_id": payload.get("film_id") or env.get("film_id"),
                "film_title": payload.get("film_title") or env.get("film_title"),
                "topic": payload.get("topic"),
                "parent_id": payload.get("parent_message_id") or payload.get("reply_to_message_id"),
            }
    finally:
        conn.close()

    by_core: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in events_by_id.values():
        tk = text_key(item["text"])
        if tk in c1_text_keys:
            continue
        core = btc_core_skeleton(item["text"], film_titles, item.get("film_title"))
        if not core:
            continue
        if not include_unseen_variants_of_v1_cores and core in c1_btc_cores:
            continue
        by_core[core].append(item)

    expanded: list[dict[str, Any]] = []
    seen_texts: set[str] = set(c1_text_keys)
    topic_counts: Counter[str] = Counter()

    for core in sorted(by_core):
        candidates = sorted(by_core[core], key=lambda x: x["mid"])
        selected_sigs: set[tuple[Any, ...]] = set()
        picked: list[dict[str, Any]] = []
        # Pass 1: maximize surface diversity (accented vs unaccented, prefix styles)
        for cand in candidates:
            tk = text_key(cand["text"])
            if tk in seen_texts:
                continue
            sig = _surface_signature(cand["text"], film_titles, cand.get("film_title"))
            if sig not in selected_sigs:
                selected_sigs.add(sig)
                picked.append(cand)
                seen_texts.add(tk)
            if len(picked) >= max_per_core:
                break
        # Pass 2: if a helpful core (e.g. technical_issue positive/negative) still has room, add another device/film example
        if len(picked) < max_per_core and candidates[0].get("topic") in {"technical_issue", "feedback", "spoiler"}:
            for cand in candidates:
                tk = text_key(cand["text"])
                if tk in seen_texts:
                    continue
                picked.append(cand)
                seen_texts.add(tk)
                if len(picked) >= max_per_core:
                    break

        fam = btc_family_id(core)
        for cand in picked:
            parent_id = cand.get("parent_id")
            parent_text = text_by_msg_id.get(str(parent_id), "") if parent_id else ""
            raw_ann = _label_btc_event(cand["text"], core, cand.get("topic"))
            canon_ann = canonical(raw_ann, cand["text"])
            expanded.append({
                "id": f"btc_synthetic:{cand['mid']}",
                "source": "btc_synthetic",
                "text": cand["text"],
                "film_id": cand.get("film_id"),
                "parent_id": parent_id,
                "parent_text": parent_text,
                "aspect_labels": None,
                "annotation": canon_ann,
                "label_origin": "codex_curated_v2",
                "family": fam,
                "btc_core": core,
                "btc_topic": cand.get("topic"),
                "derived_from": None,
                "text_key": text_key(cand["text"]),
            })
            topic_counts[str(cand.get("topic") or "unknown")] += 1

    summary = {
        "n_unique_events": len(events_by_id),
        "n_c1_btc_cores": len(c1_btc_cores),
        "n_new_cores_selected": len(by_core),
        "n_expanded_records": len(expanded),
        "topic_counts": dict(topic_counts.most_common()),
    }
    return expanded, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract curated unseen-core BTC comments for corpus v2.")
    parser.add_argument("--sqlite", type=Path, default=DEFAULT_SQLITE)
    parser.add_argument("--corpus-v1", type=Path, default=DEFAULT_CORPUS_V1)
    parser.add_argument("--films-kb", type=Path, default=DEFAULT_FILMS_KB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--max-per-core", type=int, default=3)
    args = parser.parse_args(argv)

    rows, summary = extract_btc_expansion(
        sqlite_path=args.sqlite,
        corpus_v1_path=args.corpus_v1,
        films_kb_path=args.films_kb,
        max_per_core=args.max_per_core,
    )
    write_rows(args.out, rows)
    print(json.dumps({"out": str(args.out), **summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
