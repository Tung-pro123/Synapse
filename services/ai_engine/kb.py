"""Knowledge Base loader for LumaPlay's 6 core tables + auxiliary policy/user tables + live WS ingestion."""

from __future__ import annotations

import csv
import json
import math
import os
import re
import threading
from collections import Counter
from pathlib import Path
from typing import Any

from .embeddings import OllamaEmbeddingClient, cosine_similarity, expand_retrieval_query
from .text_utils import normalize_vi, strip_accents, tokenize

TABLE_NAMES = (
    "films",
    "episodes",
    "schedule_history",
    "knowledge",
    "qa",
    "brand_policy",
)

AUX_TABLE_NAMES = (
    "automation_policy",
    "social_profiles",
)

ALL_TABLE_NAMES = TABLE_NAMES + AUX_TABLE_NAMES

TABLE_ALIASES = {
    "film": "films",
    "films": "films",
    "movie": "films",
    "movies": "films",
    "episode": "episodes",
    "episodes": "episodes",
    "schedule": "schedule_history",
    "schedules": "schedule_history",
    "schedule_history": "schedule_history",
    "schedulehistory": "schedule_history",
    "knowledge": "knowledge",
    "kb": "knowledge",
    "qa": "qa",
    "faq": "qa",
    "brand_policy": "brand_policy",
    "brandpolicy": "brand_policy",
    "policy": "brand_policy",
    "policies": "brand_policy",
    "automation_policy": "automation_policy",
    "automationpolicy": "automation_policy",
    "social_profile": "social_profiles",
    "social_profiles": "social_profiles",
    "socialprofiles": "social_profiles",
}

PRIMARY_ID_FIELD = {
    "films": "film_id",
    "episodes": "episode_id",
    "schedule_history": "schedule_id",
    "knowledge": "knowledge_id",
    "qa": "qa_id",
    "brand_policy": "policy_id",
    "automation_policy": "rule_id",
    "social_profiles": "social_user_id",
}

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KB_DIR = REPO_ROOT / "data" / "knowledge_base"
DEFAULT_MOCK_KB = REPO_ROOT / "data" / "samples" / "lumaplay_mock_kb.json"


def _canonical_table(name: object) -> str | None:
    if not isinstance(name, str) or not name.strip():
        return None
    key = name.strip().lower().replace("-", "_").replace(" ", "_")
    return TABLE_ALIASES.get(key)


def _first_present(row: dict[str, Any], *keys: str) -> Any:
    lower_map = {str(k).strip().lower(): v for k, v in row.items()}
    for key in keys:
        val = lower_map.get(key.lower())
        if val is not None and str(val).strip() != "":
            return val
    return None


def _parse_aliases(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except ValueError:
            pass
        return [part.strip() for part in raw.split(",") if part.strip()]
    return []


def _parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        try:
            fval = float(raw)
            return int(fval) if fval.is_integer() else None
        except ValueError:
            return None


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"true", "1", "yes", "y"}


def _normalize_row(table: str, raw: dict[str, Any], fallback_idx: int = 0) -> dict[str, Any] | None:
    row = dict(raw)
    id_field = PRIMARY_ID_FIELD[table]
    record_id = _first_present(
        row,
        id_field,
        "id",
        "source_id",
        "record_id",
        "code",
    ) or f"{table.upper()}-{fallback_idx + 1}"
    row[id_field] = str(record_id).strip()
    row["source_id"] = row[id_field]
    row["source_table"] = table

    status = _first_present(row, "status", "state")
    row["status"] = str(status).strip().lower() if status is not None else "active"
    row["effective_from"] = _first_present(
        row, "effective_from", "valid_from", "start_at", "published_at", "announced_at", "created_at"
    )
    row["effective_to"] = _first_present(
        row, "effective_to", "valid_to", "expired_at", "end_at"
    )

    if table == "films":
        row["title"] = str(_first_present(row, "title", "film_title", "name", "film_name") or "").strip()
        row["aliases"] = _parse_aliases(_first_present(row, "aliases", "other_names", "short_names"))
    elif table == "episodes":
        row["film_id"] = str(_first_present(row, "film_id", "movie_id") or "").strip()
        row["episode_number"] = _parse_int(_first_present(row, "episode_number", "ep_number", "episode_no", "number"))
        row["title"] = str(_first_present(row, "title", "episode_title", "name") or "").strip()
    elif table == "schedule_history":
        row["film_id"] = str(_first_present(row, "film_id", "movie_id") or "").strip()
        row["episode_id"] = str(_first_present(row, "episode_id") or "").strip()
        row["episode_number"] = _parse_int(_first_present(row, "episode_number", "ep_number", "episode_no"))
        row["air_time"] = _first_present(
            row, "scheduled_release_at", "air_time", "air_at", "broadcast_time", "showtime", "release_time"
        )
        row["announced_at"] = _first_present(row, "announced_at", "effective_from", "valid_from", "updated_at", "created_at")
        row["channel"] = str(_first_present(row, "channel", "platform") or "LumaPlay").strip()
        row["note"] = str(_first_present(row, "note", "reason", "description") or "").strip()
    elif table == "knowledge":
        row["category"] = str(_first_present(row, "category") or "general").strip().lower()
        row["topic"] = str(_first_present(row, "topic", "category", "tag") or "general").strip().lower()
        row["film_id"] = str(_first_present(row, "film_id", "movie_id") or "").strip() or None
        row["title"] = str(_first_present(row, "title", "name", "subject") or "").strip()
        row["sub_title"] = str(_first_present(row, "sub_title", "subtitle") or "").strip()
        row["content"] = str(_first_present(row, "content", "body", "text", "description", "answer") or "").strip()
    elif table == "qa":
        row["topic"] = str(_first_present(row, "topic", "category", "tag") or "qa").strip().lower()
        row["question"] = str(_first_present(row, "question", "Câu hỏi", "q", "title") or "").strip()
        row["answer"] = str(_first_present(row, "answer", "Trả lời", "a", "content", "response") or "").strip()
        # Skip section header rows in BTC QA sheet (e.g., "I. Tổng quan về nền tảng")
        if not row["question"] and not row["answer"]:
            return None
    elif table == "brand_policy":
        row["policy_group"] = str(_first_present(row, "policy_group", "group") or "general").strip().lower()
        row["title"] = str(_first_present(row, "title", "name", "policy_name", "policy_group") or "").strip()
        row["rule"] = str(_first_present(row, "rule", "content", "description", "guideline", "text") or "").strip()
    elif table == "automation_policy":
        row["rule_type"] = str(_first_present(row, "rule_type") or "").strip().lower()
        row["action"] = str(_first_present(row, "action") or "").strip().upper()
    elif table == "social_profiles":
        row["is_brand_account"] = _parse_bool(_first_present(row, "is_brand_account"))
    return row


def _read_excel_workbook(file_path: Path, allowed_tables: set[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Read matching tables from an .xlsx or .xlsm workbook."""
    import openpyxl

    extracted: dict[str, list[dict[str, Any]]] = {}
    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    try:
        for sheet_name in wb.sheetnames:
            table = _canonical_table(sheet_name)
            if not table or (allowed_tables is not None and table not in allowed_tables):
                continue
            ws = wb[sheet_name]
            rows_iter = ws.iter_rows(values_only=True)
            headers = next(rows_iter, None)
            if not headers:
                continue
            clean_headers = [str(h).strip() if h is not None else "" for h in headers]
            bucket = extracted.setdefault(table, [])
            for values in rows_iter:
                if all(v is None or str(v).strip() == "" for v in values):
                    continue
                bucket.append({
                    clean_headers[i]: values[i]
                    for i in range(min(len(clean_headers), len(values)))
                    if clean_headers[i]
                })
    finally:
        wb.close()
    return extracted


def _doc_text(row: dict[str, Any]) -> str:
    table = row.get("source_table")
    if table == "knowledge":
        return f"{row.get('topic', '')} {row.get('title', '')} {row.get('sub_title', '')} {row.get('content', '')}"
    if table == "qa":
        return f"{row.get('topic', '')} {row.get('question', '')} {row.get('answer', '')}"
    return " ".join(str(v) for v in row.values() if isinstance(v, (str, int, float)))


class KnowledgeBase:
    """Thread-safe container and fast inverted index for LumaPlay tables."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]] | None = None, source_label: str = "empty") -> None:
        self._lock = threading.RLock()
        self.tables: dict[str, list[dict[str, Any]]] = {t: [] for t in ALL_TABLE_NAMES}
        self.source_label = source_label
        self._records_by_id: dict[str, dict[str, Any]] = {}
        self._films_by_id: dict[str, dict[str, Any]] = {}
        self._film_patterns: list[tuple[int, str, str, re.Pattern[str] | None, re.Pattern[str] | None, dict[str, Any]]] = []
        self._episodes_by_id: dict[str, dict[str, Any]] = {}
        self._schedules_by_film: dict[str, list[dict[str, Any]]] = {}
        self._schedules_by_film_ep: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self._films_by_ep_num: dict[int, list[dict[str, Any]]] = {}
        self._general_and_qa_rows: list[dict[str, Any]] = []
        self._general_doc_tokens: list[Counter[str]] = []
        self._general_doc_lengths: list[int] = []
        self._general_df: Counter[str] = Counter()
        self._general_avg_len: float = 1.0
        self._catalog_knowledge_by_film: dict[str, list[dict[str, Any]]] = {}
        self._social_profiles_by_id: dict[str, dict[str, Any]] = {}
        if tables:
            self.replace_tables(tables, source_label=source_label)

    def _rebuild_indexes_locked(self) -> None:
        self._films_by_id = {f["film_id"].casefold(): f for f in self.tables["films"] if f.get("film_id")}
        self._episodes_by_id = {e["episode_id"]: e for e in self.tables["episodes"] if e.get("episode_id")}

        # Precompute film title/alias matching patterns for fast O(N) scan with boundary safety
        patterns = []
        for film in self.tables["films"]:
            for cand in [film.get("title", ""), film.get("film_id", ""), *film.get("aliases", [])]:
                c_norm = normalize_vi(cand)
                c_ascii = strip_accents(cand)
                if len(c_ascii) < 2:
                    continue
                use_boundary = len(c_ascii) < 12 or " " not in c_ascii
                re_norm = re.compile(rf"(?<!\w){re.escape(c_norm)}(?!\w)") if (use_boundary and c_norm) else None
                re_ascii = re.compile(rf"(?<!\w){re.escape(c_ascii)}(?!\w)") if (use_boundary and c_ascii) else None
                patterns.append((len(c_ascii), c_norm, c_ascii, re_norm, re_ascii, film))
        patterns.sort(key=lambda item: item[0], reverse=True)
        self._film_patterns = patterns

        # Backfill episode_number on schedule_history via episode_id join & index schedules
        self._schedules_by_film = {}
        self._schedules_by_film_ep = {}
        ep_num_film_ids: dict[int, set[str]] = {}
        for ep in self.tables["episodes"]:
            ep_num = ep.get("episode_number")
            fid = ep.get("film_id")
            if ep_num is not None and fid:
                ep_num_film_ids.setdefault(ep_num, set()).add(fid)

        for sch in self.tables["schedule_history"]:
            ep_id = sch.get("episode_id")
            if sch.get("episode_number") is None and ep_id and ep_id in self._episodes_by_id:
                sch["episode_number"] = self._episodes_by_id[ep_id].get("episode_number")
            fid = sch.get("film_id")
            if not fid and ep_id and ep_id in self._episodes_by_id:
                fid = self._episodes_by_id[ep_id].get("film_id") or ""
                sch["film_id"] = fid
            ep_num = sch.get("episode_number")
            if fid:
                self._schedules_by_film.setdefault(fid, []).append(sch)
            if fid and ep_num is not None:
                self._schedules_by_film_ep.setdefault((fid, ep_num), []).append(sch)
                ep_num_film_ids.setdefault(ep_num, set()).add(fid)

        self._films_by_ep_num = {
            ep_num: [self._films_by_id[fid.casefold()] for fid in sorted(fids) if fid.casefold() in self._films_by_id]
            for ep_num, fids in ep_num_film_ids.items()
        }

        # Split Knowledge into fast general+QA index vs per-film catalog index
        self._general_and_qa_rows = []
        self._catalog_knowledge_by_film = {}
        for row in self.tables["knowledge"]:
            fid = row.get("film_id")
            if fid:
                self._catalog_knowledge_by_film.setdefault(fid, []).append(row)
            else:
                self._general_and_qa_rows.append(row)
        self._general_and_qa_rows.extend(self.tables["qa"])

        self._general_doc_tokens = []
        self._general_doc_lengths = []
        self._general_df = Counter()
        for row in self._general_and_qa_rows:
            toks = tokenize(_doc_text(row), include_ascii=True)
            counts = Counter(toks)
            self._general_doc_tokens.append(counts)
            self._general_doc_lengths.append(len(toks))
            self._general_df.update(counts.keys())
        self._general_avg_len = (
            sum(self._general_doc_lengths) / max(len(self._general_doc_lengths), 1)
        )

        self._social_profiles_by_id = {
            p["source_id"]: p for p in self.tables["social_profiles"] if p.get("source_id")
        }

    def replace_tables(self, raw_tables: dict[str, list[dict[str, Any]]], source_label: str = "custom") -> None:
        with self._lock:
            self.tables = {t: [] for t in ALL_TABLE_NAMES}
            self._records_by_id = {}
            self.source_label = source_label
            for raw_name, rows in raw_tables.items():
                table = _canonical_table(raw_name)
                if table and isinstance(rows, list):
                    for idx, row in enumerate(rows):
                        if isinstance(row, dict):
                            self._upsert_locked(table, row, idx)
            self._rebuild_indexes_locked()

    def _upsert_locked(self, table: str, raw_row: dict[str, Any], fallback_idx: int = 0) -> dict[str, Any] | None:
        norm = _normalize_row(table, raw_row, fallback_idx=fallback_idx)
        if norm is None:
            return None
        rec_id = norm["source_id"]
        rows = self.tables[table]
        for idx, existing in enumerate(rows):
            if existing["source_id"] == rec_id:
                rows[idx] = norm
                break
        else:
            rows.append(norm)
        self._records_by_id[rec_id] = norm
        return norm

    def upsert_rows(self, table: str, rows: list[dict[str, Any]]) -> int:
        canonical = _canonical_table(table)
        if not canonical:
            raise ValueError(f"Unknown KB table: {table!r}")
        with self._lock:
            count = 0
            for idx, row in enumerate(rows):
                if isinstance(row, dict):
                    if self._upsert_locked(canonical, row, fallback_idx=len(self.tables[canonical]) + idx) is not None:
                        count += 1
            if count:
                self._rebuild_indexes_locked()
            return count

    def ingest_ws_envelope(self, envelope: dict[str, Any]) -> dict[str, Any] | None:
        """Detect and upsert Knowledge Base rows delivered via WebSocket envelopes."""
        if not isinstance(envelope, dict):
            return None
        payload = envelope.get("payload")
        table = (
            _canonical_table(envelope.get("table"))
            or _canonical_table(envelope.get("entity_type"))
            or _canonical_table(envelope.get("source_table"))
            or _canonical_table(envelope.get("dataset"))
            or _canonical_table(envelope.get("collection"))
            or _canonical_table(envelope.get("type"))
        )
        if not table and isinstance(payload, dict):
            table = (
                _canonical_table(payload.get("table"))
                or _canonical_table(payload.get("entity_type"))
                or _canonical_table(payload.get("source_table"))
            )
        if not table:
            return None

        rows_source: Any = None
        if isinstance(payload, list):
            rows_source = payload
        elif isinstance(payload, dict):
            if isinstance(payload.get("rows"), list):
                rows_source = payload["rows"]
            elif isinstance(payload.get("records"), list):
                rows_source = payload["records"]
            elif isinstance(payload.get("data"), list):
                rows_source = payload["data"]
            else:
                rows_source = [payload]
        elif isinstance(envelope.get("rows"), list):
            rows_source = envelope["rows"]
        elif isinstance(envelope.get("data"), list):
            rows_source = envelope["data"]

        if not rows_source:
            return None
        upserted = self.upsert_rows(table, [r for r in rows_source if isinstance(r, dict)])
        if upserted == 0:
            return None
        return {"status": "kb_ingested", "table": table, "upserted": upserted}

    def get_record(self, source_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._records_by_id.get(source_id)
            return dict(rec) if rec is not None else None

    def get_table(self, table: str) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.tables.get(table, [])]

    def get_schedules(
        self,
        film_id: str | None = None,
        episode_number: int | None = None,
        episode_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if film_id and episode_number is not None:
                rows = self._schedules_by_film_ep.get((film_id, episode_number), [])
                return [dict(r) for r in rows]
            if film_id:
                rows = self._schedules_by_film.get(film_id, [])
                if episode_id:
                    return [dict(r) for r in rows if r.get("episode_id") == episode_id]
                return [dict(r) for r in rows]
            if episode_id:
                return [dict(r) for r in self.tables["schedule_history"] if r.get("episode_id") == episode_id]
            return [dict(r) for r in self.tables["schedule_history"]]

    def get_catalog_knowledge(self, film_id: str | None) -> list[dict[str, Any]]:
        if not film_id:
            return []
        with self._lock:
            return [dict(r) for r in self._catalog_knowledge_by_film.get(film_id, [])]

    def get_general_and_qa_index(
        self,
    ) -> tuple[list[dict[str, Any]], list[Counter[str]], list[int], Counter[str], float]:
        with self._lock:
            return (
                self._general_and_qa_rows,
                self._general_doc_tokens,
                self._general_doc_lengths,
                self._general_df,
                self._general_avg_len,
            )

    def is_brand_account(self, social_user_id: str | None) -> bool:
        if not social_user_id:
            return False
        with self._lock:
            profile = self._social_profiles_by_id.get(str(social_user_id).strip())
            return bool(profile and profile.get("is_brand_account"))

    def find_film(self, film_id: str | None = None, text: str | None = None) -> dict[str, Any] | None:
        """Find a film by explicit film_id or by title/alias match in text (accent-aware & accent-free)."""
        with self._lock:
            if film_id:
                found = self._films_by_id.get(film_id.strip().casefold())
                if found is not None:
                    return dict(found)
            if not text:
                return None
            norm_text = normalize_vi(text)
            ascii_text = strip_accents(text)
            for _length, c_norm, c_ascii, re_norm, re_ascii, film in self._film_patterns:
                matched_norm = bool(re_norm.search(norm_text)) if re_norm else (bool(c_norm) and c_norm in norm_text)
                matched_ascii = bool(re_ascii.search(ascii_text)) if re_ascii else (bool(c_ascii) and c_ascii in ascii_text)
                if matched_norm or matched_ascii:
                    return dict(film)
            return None

    def films_with_episode(self, episode_number: int) -> list[dict[str, Any]]:
        """Return distinct films that contain the given episode_number."""
        with self._lock:
            return [dict(f) for f in self._films_by_ep_num.get(episode_number, [])]

    def summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "source": self.source_label,
                "counts": {t: len(self.tables[t]) for t in TABLE_NAMES},
                "aux_counts": {t: len(self.tables[t]) for t in AUX_TABLE_NAMES},
                "total_records": sum(len(self.tables[t]) for t in TABLE_NAMES),
            }

    @classmethod
    def load_from_json(cls, path: Path | str) -> "KnowledgeBase":
        p = Path(path)
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError(f"{p}: expected a JSON object mapping table names to row lists")
        return cls(data, source_label=str(p))

    @classmethod
    def load_from_directory(cls, directory: Path | str) -> "KnowledgeBase":
        dir_path = Path(directory)
        raw_tables: dict[str, list[dict[str, Any]]] = {t: [] for t in ALL_TABLE_NAMES}
        files = sorted(
            f for f in dir_path.iterdir()
            if f.is_file() and not f.name.startswith(".") and not f.name.startswith("~$")
        )
        for file_path in files:
            suffix = file_path.suffix.lower()
            if suffix in {".xlsx", ".xlsm"}:
                for table, rows in _read_excel_workbook(file_path).items():
                    raw_tables[table].extend(rows)
            elif suffix == ".json":
                loaded = json.loads(file_path.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    for key, rows in loaded.items():
                        table = _canonical_table(key)
                        if table and isinstance(rows, list):
                            raw_tables[table].extend(r for r in rows if isinstance(r, dict))
                elif isinstance(loaded, list):
                    table = _canonical_table(file_path.stem)
                    if table:
                        raw_tables[table].extend(r for r in loaded if isinstance(r, dict))
            elif suffix == ".jsonl":
                table = _canonical_table(file_path.stem)
                if table:
                    with file_path.open(encoding="utf-8-sig") as fh:
                        for line in fh:
                            if line.strip():
                                obj = json.loads(line)
                                if isinstance(obj, dict):
                                    raw_tables[table].append(obj)
            elif suffix == ".csv":
                table = _canonical_table(file_path.stem)
                if table:
                    with file_path.open(encoding="utf-8-sig", newline="") as fh:
                        raw_tables[table].extend(csv.DictReader(fh))
        return cls(raw_tables, source_label=str(dir_path))

    @classmethod
    def load_default(cls, kb_path: Path | str | None = None) -> "KnowledgeBase":
        target = Path(kb_path) if kb_path else (
            Path(os.environ["SYNAPSE_KB_PATH"]) if os.environ.get("SYNAPSE_KB_PATH") else None
        )
        if target is not None:
            if target.is_dir():
                return cls.load_from_directory(target)
            if target.is_file():
                if target.suffix.lower() in {".xlsx", ".xlsm"}:
                    return cls(_read_excel_workbook(target), source_label=str(target))
                return cls.load_from_json(target)

        if DEFAULT_KB_DIR.is_dir():
            candidates = [
                f for f in DEFAULT_KB_DIR.iterdir()
                if f.is_file() and not f.name.startswith(".") and not f.name.startswith("~$")
            ]
            if candidates:
                kb = cls.load_from_directory(DEFAULT_KB_DIR)
                if kb.summary()["total_records"] > 0:
                    if kb.summary()["aux_counts"]["social_profiles"] == 0:
                        for folder in (REPO_ROOT / "data" / "official", REPO_ROOT / "docs"):
                            users_workbooks = sorted(folder.glob("*Social_Responder_01_Users.xlsm"))
                            if users_workbooks:
                                extra = _read_excel_workbook(users_workbooks[0], allowed_tables={"social_profiles"})
                                if extra.get("social_profiles"):
                                    kb.upsert_rows("social_profiles", extra["social_profiles"])
                                break
                    return kb

        for folder in (REPO_ROOT / "data" / "official", REPO_ROOT / "docs"):
            films_workbooks = sorted(folder.glob("*Social_Responder_02_Films.xlsm"))
            if not films_workbooks:
                continue
            tables = _read_excel_workbook(films_workbooks[0])
            users_workbooks = sorted(folder.glob("*Social_Responder_01_Users.xlsm"))
            if users_workbooks:
                tables.update(_read_excel_workbook(users_workbooks[0], allowed_tables={"social_profiles"}))
            return cls(tables, source_label=str(films_workbooks[0]))

        if DEFAULT_MOCK_KB.is_file():
            return cls.load_from_json(DEFAULT_MOCK_KB)

        return cls(source_label="empty")


def _query_matches_kb_domain(
    row: dict[str, Any],
    intent: str,
    ascii_query: str,
    requested_tiers: list[str],
) -> bool:
    """Prevent specialized policy/KB rows from leaking into unrelated intents or off-topic queries."""
    topic = str(row.get("topic") or "").lower()
    source_id = str(row.get("source_id") or "")
    if topic == "brand_guideline" or source_id == "KB0022":
        return False
    if source_id in {"KB0024", "QA-18"}:
        return intent == "technical_support" and ("e103" in ascii_query or "quyen truy cap" in ascii_query)
    if source_id == "KB0025":
        return intent == "technical_support" and ("v502" in ascii_query or "trinh phat" in ascii_query or "xoay vong" in ascii_query)
    if topic == "technical_support" or source_id in {"QA-17"}:
        return intent == "technical_support"
    if intent == "promo" and topic not in {"promo", "promotion"} and source_id != "QA-10":
        return False
    if source_id in {"KB0023", "QA-21"}:
        return intent == "legal" or any(
            kw in ascii_query for kw in ("ban quyen", "copyright", "dmca", "phap ly", "trai phep", "kien")
        )
    if source_id in {"KB0019", "QA-20"}:
        return any(kw in ascii_query for kw in ("spoil", "tiet lo", "lo ket", "ke het"))
    if topic in {"promo", "promotion"} or source_id == "QA-10":
        return intent == "promo" or any(
            kw in ascii_query for kw in ("thu20", "khuyen mai", "uu dai", "giam gia", "voucher", "ma giam")
        )
    if topic == "account" or source_id in {"KB0015", "KB0016", "QA-19"}:
        return intent in {"security", "technical_support"} or any(
            kw in ascii_query for kw in ("mat khau", "password", "khoa", "otp", "tai khoan", "dang nhap", "quen")
        )
    if topic in {"payment", "payment_policy"} or source_id in {"QA-11", "QA-12"}:
        return intent in {"pricing", "refund_complaint"} or any(
            kw in ascii_query
            for kw in ("thanh toan", "vi dien tu", "the noi dia", "the quoc te", "tru tien", "hoan tien", "hoan phi")
        )
    if source_id in {"KB0011", "QA-13"}:
        return any(kw in ascii_query for kw in ("gia han", "huy ", "tu dong", "tat gia han", "ngung gia han"))
    if topic in {"pricing", "subscription"} or source_id in {"QA-4", "QA-7", "QA-8", "QA-9"}:
        return intent == "pricing" or bool(requested_tiers) or any(
            kw in ascii_query
            for kw in ("goi ", "gia ", "bang gia", "bao nhieu tien", "gia han", "4k", "offline", "ngoai tuyen", "thiet bi")
        )
    if source_id == "QA-3":
        return any(
            kw in ascii_query
            for kw in ("thiet bi", "dien thoai", "mobile", "web", "tablet", "tv", "smart tv", "laptop", "may tinh")
        )
    if source_id in {"QA-15", "QA-16"}:
        return intent == "schedule" or any(
            kw in ascii_query for kw in ("frost", "lich", "chieu", "09/10", "10/10", "bai cu")
        )
    if source_id in {"KB0021", "QA-5"}:
        return any(kw in ascii_query for kw in ("nuoc ngoai", "quoc gia", "viet nam", "pham vi", "khu vuc"))
    if source_id in {"KB0001", "QA-2"}:
        return (
            any(kw in ascii_query for kw in ("lumaplay", "gioi thieu", "la gi", "du lieu gia lap"))
            and not any(kw in ascii_query for kw in ("phu de", "thuyet minh"))
        )
    if source_id in {"KB0017", "KB0018"}:
        return any(kw in ascii_query for kw in ("kenh ho tro", "gio ho tro", "tro giup", "lien he", "cskh", "nhan vien"))
    return True


_BM25_STOPWORDS = frozenset({
    "a", "ai", "anh", "ba", "ban", "bao", "bay", "ben", "bi", "bo", "ca", "cac", "cai", "can", "cho",
    "chua", "co", "con", "cua", "cung", "cu", "da", "dang", "day", "de", "den", "di", "do", "duoc",
    "em", "gi", "hay", "het", "hoi", "hom", "hong", "khi", "khong", "ko", "la", "lai", "lam", "len",
    "luc", "ma", "minh", "moi", "muon", "na", "nao", "nay", "nen", "neu", "ngay", "nguoi", "nha",
    "nhe", "nhi", "nhieu", "nhu", "nhung", "nua", "o", "oi", "phai", "qua", "ra", "rat", "roi",
    "sao", "sau", "se", "ta", "tai", "thay", "the", "them", "thi", "toi", "tren", "trong", "tu",
    "va", "vao", "van", "vay", "ve", "vi", "voi", "vua", "xem", "xin", "ad", "admin",
    "à", "ạ", "bạn", "bên", "bị", "cả", "cần", "chưa", "có", "còn", "của", "cũng", "cứ", "đã",
    "đang", "đây", "đến", "để", "đi", "đó", "được", "gì", "hết", "hỏi", "hôm", "hông", "không",
    "là", "lại", "làm", "lên", "lúc", "mà", "mình", "mọi", "mới", "muốn", "nào", "này", "nên",
    "nếu", "người", "nhà", "nhé", "nhỉ", "nhiều", "như", "nhưng", "nữa", "ở", "ơi", "phải",
    "quá", "rất", "rồi", "tại", "thấy", "thế", "thêm", "thì", "tôi", "trên", "từ", "và", "vào",
    "vậy", "về", "vì", "với", "vừa", "vẫn",
})


def bm25_rank_cached(
    query_text: str,
    rows: list[dict[str, Any]],
    doc_tokens: list[Counter[str]],
    doc_lengths: list[int],
    df: Counter[str],
    avg_len: float,
    intent: str,
) -> list[tuple[float, dict[str, Any]]]:
    """Score pre-tokenized rows with Vietnamese BM25 + LumaPlay intent/tier boosting."""
    if not rows:
        return []
    ascii_query = strip_accents(query_text)
    collapsed_ascii = re.sub(r"([a-z])\1{2,}", r"\1", ascii_query)
    effective_query = query_text
    if intent == "technical_support" and any(
        kw in collapsed_ascii for kw in ("lag", "hinh bi dung", "dung hinh", "giat", "tai cham")
    ) and "e103" not in ascii_query and "v502" not in ascii_query:
        effective_query = f"{query_text} video tai cham"
    query_tokens = set(tokenize(effective_query, include_ascii=True))
    meaningful_tokens = {tok for tok in query_tokens if tok not in _BM25_STOPWORDS and len(tok) > 1}
    if not meaningful_tokens:
        return []
    n_docs = len(rows)
    requested_tiers = [
        t for t in ("free", "cine", "plus", "premium", "vip", "tieu chuan")
        if re.search(rf"(?<!\w){t}(?!\w)", ascii_query)
    ]
    scored: list[tuple[float, dict[str, Any]]] = []

    for row, counts, length in zip(rows, doc_tokens, doc_lengths):
        if not length:
            continue
        matched_terms = meaningful_tokens.intersection(counts)
        if not matched_terms:
            continue
        score = 0.0
        for term in matched_terms:
            freq_df = df[term]
            idf = math.log1p((n_docs - freq_df + 0.5) / (freq_df + 0.5))
            tf = counts[term]
            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / max(avg_len, 1.0)))

        if score < 0.6:
            continue

        topic = str(row.get("topic") or "").lower()
        doc_ascii = strip_accents(_doc_text(row))
        if not _query_matches_kb_domain(row, intent, ascii_query, requested_tiers):
            continue
        if (intent == topic) or (intent == "promo" and topic == "promotion") or (intent == "pricing" and topic == "subscription"):
            score += 1.5
        if row.get("source_table") == "knowledge":
            score += 15.0 if requested_tiers else 8.0

        title_ascii = strip_accents(row.get("title") or row.get("question") or "")
        if requested_tiers:
            if any(re.search(rf"(?<!\w){t}(?!\w)", title_ascii) for t in requested_tiers):
                score += 6.0
            elif any(re.search(rf"(?<!\w){t}(?!\w)", title_ascii) for t in ("free", "cine", "plus", "premium", "vip", "tieu chuan")):
                # Document is explicitly titled for a DIFFERENT subscription tier
                continue
            elif any(re.search(rf"(?<!\w){t}(?!\w)", doc_ascii) for t in requested_tiers):
                score += 2.0
        if "thu20" in ascii_query and "thu20" in doc_ascii:
            score += 3.0
        if "e103" in ascii_query and "e103" in doc_ascii:
            score += 4.0
        if "v502" in ascii_query and "v502" in doc_ascii:
            score += 4.0

        if score >= 0.6:
            enriched = dict(row)
            enriched["_score"] = score
            scored.append((score, enriched))

    scored.sort(key=lambda item: (-item[0], item[1]["source_id"]))
    return scored


def hybrid_rank_cached(
    query_text: str,
    rows: list[dict[str, Any]],
    doc_tokens: list[Counter[str]],
    doc_lengths: list[int],
    df: Counter[str],
    avg_len: float,
    intent: str,
    embed_client: OllamaEmbeddingClient | None = None,
    min_cosine: float = 0.72,
    rrf_k: int = 60,
) -> tuple[list[tuple[float, dict[str, Any]]], str]:
    """Rank general KB & QA docs with BM25 + Ollama Semantic Vector via Reciprocal Rank Fusion (RRF)."""
    if not rows:
        return [], "bm25_only"

    expanded_query = expand_retrieval_query(query_text)
    bm25_ranked = bm25_rank_cached(expanded_query, rows, doc_tokens, doc_lengths, df, avg_len, intent)

    bm25_scores: dict[str, float] = {}
    bm25_ranks: dict[str, int] = {}
    bm25_rows: dict[str, dict[str, Any]] = {}
    for idx, (sc, row) in enumerate(bm25_ranked, start=1):
        sid = row["source_id"]
        bm25_scores[sid] = float(sc)
        bm25_ranks[sid] = idx
        enriched = dict(row)
        enriched["_bm25_score"] = round(float(sc), 4)
        enriched["_vector_score"] = 0.0
        bm25_rows[sid] = enriched

    if embed_client is None or not embed_client.is_enabled:
        return [(bm25_scores[r["source_id"]], bm25_rows[r["source_id"]]) for _, r in bm25_ranked], "bm25_only"

    doc_texts = [_doc_text(r) for r in rows]
    doc_vecs = embed_client.embed_documents(doc_texts)
    q_vec = embed_client.embed_query(expanded_query)
    if doc_vecs is None or q_vec is None or len(doc_vecs) != len(rows):
        return [(bm25_scores[r["source_id"]], bm25_rows[r["source_id"]]) for _, r in bm25_ranked], "bm25_only"

    ascii_orig = strip_accents(query_text)
    ascii_expanded = strip_accents(expanded_query)
    all_tiers = ("free", "cine", "plus", "premium", "vip", "tieu chuan")
    orig_tiers = [t for t in all_tiers if re.search(rf"(?<!\w){t}(?!\w)", ascii_orig)]
    target_tiers = orig_tiers or [t for t in all_tiers if re.search(rf"(?<!\w){t}(?!\w)", ascii_expanded)]
    explicit_codes = [c for c in ("e103", "v502", "thu20") if re.search(rf"(?<!\w){c}(?!\w)", ascii_orig)]

    row_by_id: dict[str, dict[str, Any]] = {}
    vec_candidates: list[tuple[float, dict[str, Any]]] = []
    vec_scores: dict[str, float] = {}

    for row, dvec in zip(rows, doc_vecs):
        sid = row["source_id"]
        row_by_id[sid] = row
        topic = str(row.get("topic") or "").lower()
        if not _query_matches_kb_domain(row, intent, ascii_expanded, target_tiers):
            continue

        title_ascii = strip_accents(row.get("title") or row.get("question") or "")
        doc_ascii = strip_accents(_doc_text(row))
        if orig_tiers:
            if not any(re.search(rf"(?<!\w){t}(?!\w)", title_ascii) for t in orig_tiers):
                if any(re.search(rf"(?<!\w){t}(?!\w)", title_ascii) for t in all_tiers):
                    continue
        if explicit_codes and sid not in bm25_ranks:
            if not any(c in doc_ascii for c in explicit_codes):
                continue

        sim = float(cosine_similarity(q_vec, dvec))
        vec_scores[sid] = sim
        if sim >= min_cosine:
            vec_candidates.append((sim, row))

    vec_candidates.sort(key=lambda item: (-item[0], item[1]["source_id"]))
    vec_ranks: dict[str, int] = {row["source_id"]: idx for idx, (_, row) in enumerate(vec_candidates, start=1)}

    candidate_ids = set(bm25_ranks.keys()) | set(vec_ranks.keys())
    fused: list[tuple[float, dict[str, Any]]] = []
    for sid in candidate_ids:
        row = row_by_id.get(sid)
        if row is None:
            continue
        r_b = bm25_ranks.get(sid)
        r_v = vec_ranks.get(sid)
        rrf = (1.0 / (rrf_k + r_b) if r_b is not None else 0.0) + (
            1.0 / (rrf_k + r_v) if r_v is not None else 0.0
        )

        # Keep authoritative knowledge precedence & explicit tier/code tie-breakers
        if row.get("source_table") == "knowledge":
            rrf += 0.008
        title_ascii = strip_accents(row.get("title") or row.get("question") or "")
        doc_ascii = strip_accents(_doc_text(row))
        if target_tiers and any(re.search(rf"(?<!\w){t}(?!\w)", title_ascii) for t in target_tiers):
            rrf += 0.004
        if explicit_codes and any(c in doc_ascii for c in explicit_codes):
            rrf += 0.004

        enriched = dict(row)
        enriched["_score"] = round(rrf, 6)
        enriched["_bm25_score"] = round(bm25_scores.get(sid, 0.0), 4)
        enriched["_vector_score"] = round(vec_scores.get(sid, 0.0), 4)
        fused.append((enriched["_score"], enriched))

    fused.sort(key=lambda item: (-item[0], item[1]["source_id"]))
    return fused, "hybrid_bm25_vector"
