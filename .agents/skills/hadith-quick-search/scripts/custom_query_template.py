from __future__ import annotations

"""Quick customizable query script over data/sunnah.db (edit KEYWORDS / flags and run with `py`)."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys

WORKSPACE_ROOT = Path(__file__).resolve().parents[4]
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from scripts.pipeline.common_models import DEFAULT_DB_PATH
from scripts.sunnah_cli import build_safe_fts_query, open_readonly

# === عدّل هذه الإعدادات السريعة فقط لأي جرد مخصص ===
KEYWORDS = "ابل* OR بعير* OR جمل* OR ناقه*"
INCLUDE_MAWQUF = False
INCLUDE_MAQTU = False
LIMIT = 50


def run_custom_query(
    keywords: str = KEYWORDS,
    *,
    include_mawquf: bool = INCLUDE_MAWQUF,
    include_maqtu: bool = INCLUDE_MAQTU,
    limit: int = LIMIT,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[dict]:
    fts_query = build_safe_fts_query(keywords)
    conn = open_readonly(db_path)
    try:
        sql = """
            WITH fts AS (
                SELECT rowid AS hadith_id, bm25(hadiths_fts, 10.0, 2.0, 1.0) AS score
                FROM hadiths_fts WHERE hadiths_fts MATCH ?
            )
            SELECT
                h.id AS hadith_id, b.book_id, b.name_ar, b.edition_ar, b.tier,
                h.vol, h.page_num, h.hadith_num, h.chapter_ar, h.sahabi_name,
                h.matn_original, h.narration_type, h.grade_tier,
                h.grade_authenticated_by, h.grade_weakened_by, h.grade_note_ar,
                h.takhrij_other_sources, h.cluster_id, fts.score AS bm25_score
            FROM fts
            JOIN hadiths h ON h.id = fts.hadith_id
            JOIN books b ON b.book_id = h.book_id
            WHERE h.narration_type IN ('marfu', 'qudsi', 'muallaq')
               OR (? = 1 AND h.narration_type = 'mawquf')
               OR (? = 1 AND h.narration_type = 'maqtu')
            ORDER BY b.tier ASC, fts.score ASC
            LIMIT ?
        """
        rows = []
        for r in conn.execute(sql, (fts_query, int(include_mawquf), int(include_maqtu), limit)).fetchall():
            d = dict(r)
            d["takhrij_other_sources"] = json.loads(d["takhrij_other_sources"] or "[]")
            rows.append(d)
        return rows
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Customizable quick FTS5 query script on data/sunnah.db.")
    parser.add_argument("--keywords", default=KEYWORDS)
    parser.add_argument("--include-mawquf", action="store_true", default=INCLUDE_MAWQUF)
    parser.add_argument("--include-maqtu", action="store_true", default=INCLUDE_MAQTU)
    parser.add_argument("--limit", type=int, default=LIMIT)
    parser.add_argument("--out", type=Path, default=Path("custom_results.json"))
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    args = parser.parse_args(argv)

    rows = run_custom_query(
        args.keywords,
        include_mawquf=args.include_mawquf,
        include_maqtu=args.include_maqtu,
        limit=args.limit,
        db_path=args.db,
    )
    args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Found {len(rows)} unique hadiths -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
