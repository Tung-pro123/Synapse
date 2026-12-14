"""Load official BTC .xlsm datasets into SQLite (synapse.db) and export JSON for RAG."""

import asyncio
import json
import logging
import os
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET
import zipfile

from services.sync_and_eval.db import get_db, init_db

ROOT_DIR = Path(__file__).resolve().parents[2]
OFFICIAL_DIR = ROOT_DIR / "data" / "official"
KB_EXPORT_DIR = ROOT_DIR / "data" / "knowledge_base"

NS = {
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}


def _col_index(cell_ref: str) -> int:
    """Convert Excel column letters (e.g., 'AB12') to 0-based index."""
    letters = re.match(r"([A-Z]+)", cell_ref or "")
    if not letters:
        return 0
    idx = 0
    for ch in letters.group(1):
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def read_xlsm_sheets(xlsm_path: Path, target_sheets: set[str]) -> dict[str, list[dict[str, str]]]:
    """Parse requested sheets from an .xlsm workbook using stdlib zipfile + ElementTree."""
    result: dict[str, list[dict[str, str]]] = {}
    with zipfile.ZipFile(xlsm_path) as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst_root.findall(".//s:si", NS):
                shared_strings.append("".join(t.text or "" for t in si.findall(".//s:t", NS)))

        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map = {el.attrib["Id"]: el.attrib["Target"] for el in rels_root}

        for sheet_el in wb_root.findall(".//s:sheet", NS):
            name = sheet_el.attrib["name"]
            if name not in target_sheets:
                continue

            rid = sheet_el.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]
            target = "xl/" + rel_map[rid].lstrip("/")
            if target not in zf.namelist():
                target = rel_map[rid].lstrip("/")

            ws_root = ET.fromstring(zf.read(target))
            rows_el = ws_root.findall(".//s:sheetData/s:row", NS)
            if not rows_el:
                result[name] = []
                continue

            def parse_row(row_el: ET.Element) -> list[str]:
                cells: dict[int, str] = {}
                max_col = 0
                for c in row_el.findall("s:c", NS):
                    col_i = _col_index(c.attrib.get("r", "A1"))
                    max_col = max(max_col, col_i)
                    c_type = c.attrib.get("t")
                    if c_type == "inlineStr":
                        val = "".join(t.text or "" for t in c.findall(".//s:t", NS))
                    else:
                        v = c.find("s:v", NS)
                        val = v.text if v is not None and v.text is not None else ""
                        if c_type == "s" and val != "":
                            val = shared_strings[int(val)]
                    cells[col_i] = val
                return [cells.get(i, "") for i in range(max_col + 1)]

            headers = [h.strip() for h in parse_row(rows_el[0])]
            records: list[dict[str, str]] = []
            for row_el in rows_el[1:]:
                vals = parse_row(row_el)
                if not any(vals):
                    continue
                rec = {headers[i]: (vals[i] if i < len(vals) else "") for i in range(len(headers)) if headers[i]}
                records.append(rec)
            result[name] = records

    return result


async def load_all(
    db_path: Path | None = None, export_json: bool = True, *, export_dir: Path = KB_EXPORT_DIR,
) -> dict[str, int]:
    """Load official Users and Films .xlsm sheets into SQLite and optionally export JSON files."""
    target_db = db_path or Path(os.getenv("SYNAPSE_DASHBOARD_DB") or Path(__file__).resolve().parent / "synapse.db")
    await init_db(target_db)
    if export_json:
        export_dir.mkdir(parents=True, exist_ok=True)

    users_xlsm = OFFICIAL_DIR / "Social_Responder_01_Users.xlsm"
    films_xlsm = OFFICIAL_DIR / "Social_Responder_02_Films.xlsm"

    # Privacy by Design: load only Social_Profiles (never join with Users)
    user_sheets = read_xlsm_sheets(users_xlsm, {"Social_Profiles"})
    film_sheets = read_xlsm_sheets(
        films_xlsm,
        {"Films", "Episodes", "Schedule_History", "Knowledge", "QA", "Brand_Policy", "Automation_Policy"},
    )

    counts: dict[str, int] = {}
    async with get_db(target_db) as db:
        await db.execute("DELETE FROM kb_social_profiles")
        await db.executemany(
            """
            INSERT OR REPLACE INTO kb_social_profiles
            (social_user_id, platform, display_alias, profile_created_at, is_brand_account, moderation_note)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r.get("social_user_id", ""),
                    r.get("platform", ""),
                    r.get("display_alias", ""),
                    r.get("profile_created_at", ""),
                    r.get("is_brand_account", ""),
                    r.get("moderation_note", ""),
                )
                for r in user_sheets.get("Social_Profiles", [])
                if r.get("social_user_id")
            ],
        )
        counts["Social_Profiles"] = len(user_sheets.get("Social_Profiles", []))

        await db.execute("DELETE FROM kb_films")
        await db.executemany(
            """
            INSERT OR REPLACE INTO kb_films
            (film_id, title, content_type, genre, subgenre, language, origin_country, age_rating, release_at, runtime_minutes, synopsis, access_tier, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r.get("film_id", ""),
                    r.get("title", ""),
                    r.get("content_type", ""),
                    r.get("genre", ""),
                    r.get("subgenre", ""),
                    r.get("language", ""),
                    r.get("origin_country", ""),
                    r.get("age_rating", ""),
                    r.get("release_at", ""),
                    r.get("runtime_minutes", ""),
                    r.get("synopsis", ""),
                    r.get("access_tier", ""),
                    r.get("status", ""),
                )
                for r in film_sheets.get("Films", [])
                if r.get("film_id")
            ],
        )
        counts["Films"] = len(film_sheets.get("Films", []))

        await db.execute("DELETE FROM kb_episodes")
        await db.executemany(
            """
            INSERT OR REPLACE INTO kb_episodes
            (episode_id, film_id, season, episode_number, episode_title, runtime_minutes, available_from, is_finale)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r.get("episode_id", ""),
                    r.get("film_id", ""),
                    r.get("season", ""),
                    r.get("episode_number", ""),
                    r.get("episode_title", ""),
                    r.get("runtime_minutes", ""),
                    r.get("available_from", ""),
                    r.get("is_finale", ""),
                )
                for r in film_sheets.get("Episodes", [])
                if r.get("episode_id")
            ],
        )
        counts["Episodes"] = len(film_sheets.get("Episodes", []))

        await db.execute("DELETE FROM kb_schedule_history")
        await db.executemany(
            """
            INSERT OR REPLACE INTO kb_schedule_history
            (schedule_id, film_id, episode_id, announced_at, scheduled_release_at, valid_from, valid_to, channel, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r.get("schedule_id", ""),
                    r.get("film_id", ""),
                    r.get("episode_id", ""),
                    r.get("announced_at", ""),
                    r.get("scheduled_release_at", ""),
                    r.get("valid_from", ""),
                    r.get("valid_to", ""),
                    r.get("channel", ""),
                    r.get("note", ""),
                )
                for r in film_sheets.get("Schedule_History", [])
                if r.get("schedule_id")
            ],
        )
        counts["Schedule_History"] = len(film_sheets.get("Schedule_History", []))

        await db.execute("DELETE FROM kb_knowledge WHERE source_id NOT LIKE 'KB_ADMIN_%'")
        await db.executemany(
            """
            INSERT INTO kb_knowledge
            (source_id, category, topic, title, sub_title, content, text, urls, film_id, valid_from, valid_to, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r.get("source_id", ""),
                    r.get("category", ""),
                    r.get("topic", ""),
                    r.get("title", ""),
                    r.get("sub_title", ""),
                    r.get("content", ""),
                    r.get("text", ""),
                    r.get("urls", ""),
                    r.get("film_id", ""),
                    r.get("valid_from", ""),
                    r.get("valid_to", ""),
                    r.get("updated_at", ""),
                )
                for r in film_sheets.get("Knowledge", [])
            ],
        )
        counts["Knowledge"] = len(film_sheets.get("Knowledge", []))

        await db.execute("DELETE FROM kb_qa")
        await db.executemany(
            "INSERT OR REPLACE INTO kb_qa (stt, question, answer) VALUES (?, ?, ?)",
            [
                (r.get("STT", ""), r.get("Câu hỏi", ""), r.get("Trả lời", ""))
                for r in film_sheets.get("QA", [])
                if r.get("STT")
            ],
        )
        counts["QA"] = len(film_sheets.get("QA", []))

        await db.execute("DELETE FROM kb_brand_policy")
        await db.executemany(
            """
            INSERT OR REPLACE INTO kb_brand_policy
            (policy_id, policy_group, rule, severity, example, effective_from)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r.get("policy_id", ""),
                    r.get("policy_group", ""),
                    r.get("rule", ""),
                    r.get("severity", ""),
                    r.get("example", ""),
                    r.get("effective_from", ""),
                )
                for r in film_sheets.get("Brand_Policy", [])
                if r.get("policy_id")
            ],
        )
        counts["Brand_Policy"] = len(film_sheets.get("Brand_Policy", []))

        await db.execute("DELETE FROM kb_automation_policy")
        await db.executemany(
            """
            INSERT OR REPLACE INTO kb_automation_policy
            (rule_id, rule_type, condition, action, setting_value, comment)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r.get("rule_id", ""),
                    r.get("rule_type", ""),
                    r.get("condition", ""),
                    r.get("action", ""),
                    r.get("setting_value", ""),
                    r.get("comment", ""),
                )
                for r in film_sheets.get("Automation_Policy", [])
                if r.get("rule_id")
            ],
        )
        counts["Automation_Policy"] = len(film_sheets.get("Automation_Policy", []))

        await db.commit()

    # Export clean JSON files to data/knowledge_base/ for AI Engine (including anonymized Social_Profiles only)
    if export_json:
        for sheet_name, rows in {**film_sheets, **user_sheets}.items():
            out_file = export_dir / f"{sheet_name.lower()}.json"
            out_file.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    return counts


_sync_lock = asyncio.Lock()
_last_excel_mtimes: tuple[float, float] | None = None
_logger = logging.getLogger("synapse.excel_sync")


def _get_excel_mtimes() -> tuple[float, float] | None:
    users_xlsm = OFFICIAL_DIR / "Social_Responder_01_Users.xlsm"
    films_xlsm = OFFICIAL_DIR / "Social_Responder_02_Films.xlsm"
    if not users_xlsm.exists() or not films_xlsm.exists():
        return None
    return (users_xlsm.stat().st_mtime, films_xlsm.stat().st_mtime)


async def sync_if_excel_changed(force: bool = False, db_path: Path | None = None) -> dict[str, int] | None:
    """Automatically reload SQLite KB tables whenever either official .xlsm file is updated."""
    global _last_excel_mtimes
    current = _get_excel_mtimes()
    if current is None:
        return None
    if not force and _last_excel_mtimes == current:
        return None

    async with _sync_lock:
        current = _get_excel_mtimes()
        if current is None or (not force and _last_excel_mtimes == current):
            return None
        try:
            counts = await load_all(db_path=db_path)
            _last_excel_mtimes = current
            _logger.info("Auto-synced Excel workbooks into SQLite: %s", counts)
            return counts
        except PermissionError as exc:
            _logger.warning("Excel file temporarily locked during save, skipping sync: %s", exc)
            return None


if __name__ == "__main__":
    loaded = asyncio.run(load_all())
    print("OFFICIAL_DATA_LOADED:", json.dumps(loaded, ensure_ascii=False))
