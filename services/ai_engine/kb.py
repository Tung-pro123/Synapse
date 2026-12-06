"""Knowledge Base loader for LumaPlay's 6 tables + live WebSocket KB ingestion."""

from __future__ import annotations

import csv
import json
import os
import threading
from pathlib import Path
from typing import Any

from .text_utils import normalize_vi, strip_accents

TABLE_NAMES = (
    "films",
    "episodes",
    "schedule_history",
    "knowledge",
    "qa",
    "brand_policy",
)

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
}

PRIMARY_ID_FIELD = {
    "films": "film_id",
    "episodes": "episode_id",
    "schedule_history": "schedule_id",
    "knowledge": "knowledge_id",
    "qa": "qa_id",
    "brand_policy": "policy_id",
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
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def _normalize_row(table: str, raw: dict[str, Any], fallback_idx: int = 0) -> dict[str, Any]:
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
        row["air_time"] = _first_present(row, "scheduled_release_at", "air_time", "air_at", "broadcast_time", "showtime", "release_time")
        row["announced_at"] = _first_present(row, "announced_at", "effective_from", "updated_at", "created_at")
        row["channel"] = str(_first_present(row, "channel", "platform") or "LumaPlay").strip()
        row["note"] = str(_first_present(row, "note", "reason", "description") or "").strip()
    elif table == "knowledge":
        row["topic"] = str(_first_present(row, "topic", "category", "tag") or "general").strip().lower()
        row["title"] = str(_first_present(row, "title", "name", "subject") or "").strip()
        row["content"] = str(_first_present(row, "content", "body", "text", "description", "answer") or "").strip()
    elif table == "qa":
        row["topic"] = str(_first_present(row, "topic", "category", "tag") or "qa").strip().lower()
        row["question"] = str(_first_present(row, "question", "Câu hỏi", "q", "title") or "").strip()
        row["answer"] = str(_first_present(row, "answer", "Trả lời", "a", "content", "response") or "").strip()
    elif table == "brand_policy":
        row["title"] = str(_first_present(row, "title", "name", "policy_name") or "").strip()
        row["rule"] = str(_first_present(row, "rule", "content", "description", "guideline", "text") or "").strip()
    return row


class KnowledgeBase:
    """Thread-safe container for the 6 LumaPlay lookup tables."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]] | None = None, source_label: str = "empty") -> None:
        self._lock = threading.RLock()
        self.tables: dict[str, list[dict[str, Any]]] = {t: [] for t in TABLE_NAMES}
        self.source_label = source_label
        self._records_by_id: dict[str, dict[str, Any]] = {}
        if tables:
            self.replace_tables(tables, source_label=source_label)

    def replace_tables(self, raw_tables: dict[str, list[dict[str, Any]]], source_label: str = "custom") -> None:
        with self._lock:
            self.tables = {t: [] for t in TABLE_NAMES}
            self._records_by_id = {}
            self.source_label = source_label
            for raw_name, rows in raw_tables.items():
                table = _canonical_table(raw_name)
                if table and isinstance(rows, list):
                    for idx, row in enumerate(rows):
                        if isinstance(row, dict):
                            self._upsert_locked(table, row, idx)

    def _upsert_locked(self, table: str, raw_row: dict[str, Any], fallback_idx: int = 0) -> dict[str, Any]:
        norm = _normalize_row(table, raw_row, fallback_idx=fallback_idx)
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
                    self._upsert_locked(canonical, row, fallback_idx=len(self.tables[canonical]) + idx)
                    count += 1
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

    def find_film(self, film_id: str | None = None, text: str | None = None) -> dict[str, Any] | None:
        """Find a film by explicit film_id or by title/alias match in text (accent-aware & accent-free)."""
        with self._lock:
            films = self.tables["films"]
            if film_id:
                target = film_id.strip().casefold()
                for film in films:
                    if film["film_id"].casefold() == target:
                        return dict(film)
            if not text:
                return None
            norm_text = normalize_vi(text)
            ascii_text = strip_accents(text)
            best: tuple[int, dict[str, Any]] | None = None
            for film in films:
                candidates = [film.get("title", ""), film.get("film_id", ""), *film.get("aliases", [])]
                for cand in candidates:
                    c_norm = normalize_vi(cand)
                    c_ascii = strip_accents(cand)
                    if len(c_ascii) < 2:
                        continue
                    if (c_norm and c_norm in norm_text) or (c_ascii and c_ascii in ascii_text):
                        score = len(c_ascii)
                        if best is None or score > best[0]:
                            best = (score, dict(film))
            return best[1] if best else None

    def films_with_episode(self, episode_number: int) -> list[dict[str, Any]]:
        """Return distinct films that contain the given episode_number."""
        with self._lock:
            film_ids = {
                ep["film_id"]
                for ep in self.tables["episodes"]
                if ep.get("episode_number") == episode_number and ep.get("film_id")
            }
            for sch in self.tables["schedule_history"]:
                if sch.get("episode_number") == episode_number and sch.get("film_id"):
                    film_ids.add(sch["film_id"])
            return [dict(f) for f in self.tables["films"] if f["film_id"] in film_ids]

    def summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "source": self.source_label,
                "counts": {t: len(self.tables[t]) for t in TABLE_NAMES},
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
        raw_tables: dict[str, list[dict[str, Any]]] = {t: [] for t in TABLE_NAMES}
        files = sorted(
            f for f in dir_path.iterdir()
            if f.is_file() and not f.name.startswith(".") and not f.name.startswith("~$")
        )
        for file_path in files:
            suffix = file_path.suffix.lower()
            if suffix in {".xlsx", ".xlsm"}:
                import openpyxl

                wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
                try:
                    for sheet_name in wb.sheetnames:
                        table = _canonical_table(sheet_name)
                        if not table:
                            continue
                        ws = wb[sheet_name]
                        rows_iter = ws.iter_rows(values_only=True)
                        headers = next(rows_iter, None)
                        if not headers:
                            continue
                        clean_headers = [str(h).strip() if h is not None else "" for h in headers]
                        for values in rows_iter:
                            if all(v is None or str(v).strip() == "" for v in values):
                                continue
                            row = {
                                clean_headers[i]: values[i]
                                for i in range(min(len(clean_headers), len(values)))
                                if clean_headers[i]
                            }
                            raw_tables[table].append(row)
                finally:
                    wb.close()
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
                    # Load single workbook using parent logic on a single-file scan
                    kb = cls(source_label=str(target))
                    import openpyxl
                    wb = openpyxl.load_workbook(target, read_only=True, data_only=True)
                    try:
                        for sheet_name in wb.sheetnames:
                            table = _canonical_table(sheet_name)
                            if not table:
                                continue
                            ws = wb[sheet_name]
                            rows_iter = ws.iter_rows(values_only=True)
                            headers = next(rows_iter, None)
                            if not headers:
                                continue
                            clean_headers = [str(h).strip() if h is not None else "" for h in headers]
                            rows = []
                            for values in rows_iter:
                                if all(v is None or str(v).strip() == "" for v in values):
                                    continue
                                rows.append({
                                    clean_headers[i]: values[i]
                                    for i in range(min(len(clean_headers), len(values)))
                                    if clean_headers[i]
                                })
                            kb.upsert_rows(table, rows)
                    finally:
                        wb.close()
                    return kb
                return cls.load_from_json(target)

        if DEFAULT_KB_DIR.is_dir():
            candidates = [
                f for f in DEFAULT_KB_DIR.iterdir()
                if f.is_file() and not f.name.startswith(".") and not f.name.startswith("~$")
            ]
            if candidates:
                kb = cls.load_from_directory(DEFAULT_KB_DIR)
                if kb.summary()["total_records"] > 0:
                    return kb

        workbooks = sorted((REPO_ROOT / "docs").glob("*Social_Responder_02_Films.xlsm"))
        if workbooks:
            return cls.load_default(workbooks[0])

        if DEFAULT_MOCK_KB.is_file():
            return cls.load_from_json(DEFAULT_MOCK_KB)

        return cls(source_label="empty")
