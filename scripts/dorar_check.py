from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any, Callable
import urllib.parse
import urllib.request

WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from scripts.pipeline.common_arabic import compute_matn_hash, normalize_ar
from scripts.pipeline.common_models import DEFAULT_DB_PATH

DORAR_API_URL = "https://dorar.net/dorar_api.json?skey={query}"
MIN_REQUEST_INTERVAL_SEC = 1.5
_LAST_REQUEST_TS = 0.0

_TAG_RE = re.compile(r"<[^>]+>")
_FIELD_PATTERNS = {
    "rawi": re.compile(r"الراوي\s*:\s*([^\n|]+)"),
    "muhaddith": re.compile(r"المحدث\s*:\s*([^\n|]+)"),
    "source": re.compile(r"المصدر\s*:\s*([^\n|]+)"),
    "grade": re.compile(r"خلاصة حكم المحدث\s*:\s*([^\n|]+)"),
}


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def build_dorar_query_snippet(matn_clean: str, max_words: int = 8) -> str:
    """Select the opening concise phrase (5-8 normalized words) for targeted Dorar lookup."""
    words = [w for w in normalize_ar(matn_clean).split() if len(w) >= 2]
    return " ".join(words[:max_words])


def parse_dorar_api_payload(raw_json_text: str) -> dict[str, Any]:
    """Parse Dorar public API JSON payload into structured grading entries."""
    data = json.loads(raw_json_text)
    raw_html = ""
    if isinstance(data, dict) and isinstance(data.get("ahadith"), dict):
        raw_html = str(data["ahadith"].get("result") or "")
    elif isinstance(data, dict) and isinstance(data.get("result"), str):
        raw_html = data["result"]

    entries: list[dict[str, str]] = []
    # Split blocks around 'خلاصة حكم المحدث' or div separators
    blocks = re.split(r"--------------+", _TAG_RE.sub("\n", html.unescape(raw_html)))
    for blk in blocks:
        clean_blk = re.sub(r"[ \t]+", " ", blk).strip()
        if not clean_blk or "خلاصة حكم المحدث" not in clean_blk:
            continue
        item: dict[str, str] = {}
        for k, pat in _FIELD_PATTERNS.items():
            m = pat.search(clean_blk)
            if m:
                item[k] = m.group(1).strip(" .،؛-")
        if item.get("grade"):
            entries.append(item)

    summary_grade = "؛ ".join(
        dict.fromkeys(
            f"{e['grade']} ({e.get('muhaddith', 'الدرر')})" if e.get("muhaddith") else e["grade"]
            for e in entries[:3]
        )
    )
    return {
        "matches_count": len(entries),
        "summary_grade": summary_grade,
        "entries": entries[:5],
    }


def _default_http_fetch(snippet: str) -> str:
    global _LAST_REQUEST_TS
    elapsed = time.monotonic() - _LAST_REQUEST_TS
    if _LAST_REQUEST_TS > 0 and elapsed < MIN_REQUEST_INTERVAL_SEC:
        time.sleep(MIN_REQUEST_INTERVAL_SEC - elapsed)
    url = DORAR_API_URL.format(query=urllib.parse.quote(snippet))
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; SunnahResearchEngine/1.0)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=15.0) as resp:
        _LAST_REQUEST_TS = time.monotonic()
        return resp.read().decode("utf-8", errors="replace")


def check_dorar(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    hadith_id: int | None = None,
    text: str | None = None,
    cache_only: bool = False,
    fetcher: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Look up a single unknown hadith in dorar_cache first, then dorar.net (never mutating hadiths.grade_tier)."""
    if hadith_id is None and not (text or "").strip():
        raise ValueError("Provide either --hadith-id or --text")

    matn_hash = ""
    snippet = ""
    hadith_info: dict[str, Any] | None = None

    # 1. Read hadith metadata & check local dorar_cache
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        if hadith_id is not None:
            row = conn.execute(
                """
                SELECT h.id, h.book_id, b.name_ar AS book_name, h.hadith_num, h.matn_original,
                       h.matn_clean, h.matn_hash, h.grade_tier, h.grade_note_ar
                FROM hadiths h
                JOIN books b ON b.book_id = h.book_id
                WHERE h.id = ?
                """,
                (hadith_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"hadith_id={hadith_id} not found in {db_path}")
            hadith_info = dict(row)
            matn_hash = hadith_info["matn_hash"]
            snippet = build_dorar_query_snippet(hadith_info["matn_clean"])
        else:
            norm = normalize_ar(text or "")
            matn_hash = compute_matn_hash(norm)
            snippet = build_dorar_query_snippet(norm)

        cached = conn.execute(
            "SELECT matn_hash, query_snippet, dorar_grade, dorar_raw_json, fetched_at FROM dorar_cache WHERE matn_hash = ?",
            (matn_hash,),
        ).fetchone()
        if cached is not None:
            return {
                "source": "dorar_cache",
                "cached": True,
                "hadith": hadith_info,
                "matn_hash": cached["matn_hash"],
                "query_snippet": cached["query_snippet"],
                "dorar_grade": cached["dorar_grade"],
                "parsed": json.loads(cached["dorar_raw_json"]) if cached["dorar_raw_json"] else {},
                "fetched_at": cached["fetched_at"],
            }
    finally:
        conn.close()

    if cache_only:
        return {
            "source": "dorar_cache",
            "cached": False,
            "hadith": hadith_info,
            "matn_hash": matn_hash,
            "query_snippet": snippet,
            "dorar_grade": None,
            "parsed": {},
            "note": "Cache miss (--cache-only enabled; no network request sent).",
        }

    # 2. Fetch once from Dorar API (rate-limited) and store permanently in dorar_cache
    raw_resp = (fetcher or _default_http_fetch)(snippet)
    parsed = parse_dorar_api_payload(raw_resp)
    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    grade_str = parsed.get("summary_grade") or "لم يُعثر على نتيجة مطابقة"

    wconn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        wconn.execute("PRAGMA busy_timeout = 30000;")
        wconn.execute(
            """
            INSERT OR REPLACE INTO dorar_cache (matn_hash, query_snippet, dorar_grade, dorar_raw_json, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (matn_hash, snippet, grade_str, json.dumps(parsed, ensure_ascii=False), fetched_at),
        )
        wconn.commit()
    finally:
        wconn.close()

    return {
        "source": "dorar.net",
        "cached": False,
        "hadith": hadith_info,
        "matn_hash": matn_hash,
        "query_snippet": snippet,
        "dorar_grade": grade_str,
        "parsed": parsed,
        "fetched_at": fetched_at,
    }


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        prog="dorar_check.py",
        description="On-demand Dorar.net lookup for unknown hadiths with permanent SQLite dorar_cache.",
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    grp = parser.add_mutually_exclusive_group(required=True)
    grp.add_argument("--hadith-id", type=int, help="Hadith ID inside data/sunnah.db.")
    grp.add_argument("--text", type=str, help="Raw Arabic Matn snippet to check.")
    parser.add_argument("--cache-only", action="store_true", help="Read dorar_cache only without network access.")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    res = check_dorar(
        db_path=args.db,
        hadith_id=args.hadith_id,
        text=args.text,
        cache_only=args.cache_only,
    )
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(
        f"=== Dorar Check ({res['source']} | cached={res['cached']}) ===\n"
        f"Query: {res['query_snippet']}\n"
        f"Grade: {res['dorar_grade']}"
    )
    if res.get("hadith"):
        h = res["hadith"]
        print(f"DB Hadith: id={h['id']} | {h['book_name']} #{h['hadith_num']} (current DB grade_tier={h['grade_tier']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
