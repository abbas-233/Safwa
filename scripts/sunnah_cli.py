from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import html
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any

# Ensure workspace root is importable whether invoked as `py scripts/sunnah_cli.py` or `py -m scripts.sunnah_cli`
WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from scripts.pipeline.common_arabic import normalize_ar
from scripts.pipeline.common_models import DEFAULT_DB_PATH, ENCYCLOPEDIA_RESOURCES_DIR

VALID_TIERS = (1, 2, 3)
VALID_GRADES = ("sahih", "hasan", "mukhtalaf", "unknown")
PROPHETIC_TYPES = ("marfu", "qudsi", "muallaq")
GRADE_AR = {
    "sahih": "صحيح",
    "hasan": "حسن",
    "mukhtalaf": "مختلف فيه — الحكم للباحث",
    "unknown": "غير محكوم — يُراجع",
}
TYPE_AR = {
    "marfu": "مرفوع",
    "qudsi": "قدسي",
    "muallaq": "معلّق",
    "mawquf": "موقوف",
    "maqtu": "مقطوع",
}
DEFAULT_HTML_TEMPLATE = ENCYCLOPEDIA_RESOURCES_DIR / "encyclopedia_template.html"

# Tokenizer for safe FTS5 queries: quoted phrases, parentheses, boolean ops, or words with optional trailing *
_FTS_TOKEN_RE = re.compile(r'"[^"]*"|\(|\)|\b(?:AND|OR|NOT)\b|[^\s()"]+', re.UNICODE)


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def open_readonly(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open data/sunnah.db in lock-free WAL read-only mode safe for parallel subagents."""
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    conn.execute("PRAGMA mmap_size = 268435456;")
    conn.execute("PRAGMA cache_size = -64000;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    return conn


def build_safe_fts_query(raw_query: str) -> str:
    """Normalize Arabic query terms while safely preserving FTS5 AND/OR/NOT, quotes, parentheses, and prefix*."""
    if not raw_query or not raw_query.strip():
        raise ValueError("Empty FTS5 query")

    # Handle unbalanced double quotes gracefully
    q = raw_query.strip()
    if q.count('"') % 2 == 1:
        q = q.replace('"', " ")

    out: list[str] = []
    open_parens = 0
    for tok in _FTS_TOKEN_RE.findall(q):
        if tok == "(":
            out.append("(")
            open_parens += 1
            continue
        if tok == ")":
            if open_parens > 0 and out and out[-1] not in ("(", "AND", "OR", "NOT"):
                out.append(")")
                open_parens -= 1
            continue
        if tok in ("AND", "OR", "NOT"):
            if out and out[-1] not in ("(", "AND", "OR", "NOT"):
                out.append(tok)
            continue
        if tok.startswith('"') and tok.endswith('"'):
            inner = normalize_ar(tok[1:-1])
            if inner:
                out.append(f'"{inner}"')
            continue

        has_star = tok.endswith("*")
        base = tok[:-1] if has_star else tok
        norm = normalize_ar(base)
        if not norm:
            continue
        parts = norm.split()
        if len(parts) == 1:
            out.append(f"{parts[0]}*" if has_star else parts[0])
        else:
            for p in parts[:-1]:
                out.append(p)
            out.append(f"{parts[-1]}*" if has_star else parts[-1])

    # Strip trailing dangling operators or empty open parentheses
    while out and out[-1] in ("AND", "OR", "NOT", "("):
        if out.pop() == "(":
            open_parens -= 1
    while open_parens > 0:
        out.append(")")
        open_parens -= 1

    # Remove empty parens '()'
    joined = " ".join(out)
    joined = re.sub(r"\(\s*\)", "", joined)
    joined = re.sub(r"\s+", " ", joined).strip()
    if not joined:
        raise ValueError(f"Empty FTS5 query after normalization: {raw_query!r}")
    return joined


def _parse_row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    for jkey in ("takhrij_other_sources", "ziyadat_json"):
        if jkey in d and isinstance(d[jkey], str):
            try:
                d[jkey] = json.loads(d[jkey])
            except Exception:
                d[jkey] = []
    return d


def _format_loc(h: dict[str, Any]) -> str:
    parts: list[str] = []
    if h.get("vol"):
        parts.append(f"جـ {h['vol']}")
    if h.get("page_num"):
        parts.append(f"ص {h['page_num']}")
    if h.get("hadith_num"):
        parts.append(f"رقم {h['hadith_num']}")
    return " / ".join(parts) or "غير مرقّم"


def _attach_cluster_peers(conn: sqlite3.Connection, rows: list[dict[str, Any]]) -> None:
    """Batch-fetch sibling narrations for every non-null cluster_id and flag marfu/mawquf conflicts."""
    cids = sorted({r["cluster_id"] for r in rows if r.get("cluster_id")})
    if not cids:
        for r in rows:
            r.setdefault("cluster_peers", [])
            r.setdefault("cluster_has_marfu_mawquf_conflict", False)
        return

    by_cid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    # Chunk in batches of 400 to stay well under SQLite variable limit
    for start in range(0, len(cids), 400):
        chunk = cids[start : start + 400]
        ph = ",".join("?" for _ in chunk)
        sql = f"""
            SELECT
                h.id AS hadith_id, h.book_id, b.name_ar AS book_name, b.edition_ar, b.tier,
                h.vol, h.page_num, h.hadith_num, h.chapter_ar, h.sahabi_name,
                h.matn_original, h.grade_tier, h.grade_authenticated_by, h.grade_weakened_by,
                h.grade_note_ar, h.narration_type, h.cluster_id
            FROM hadiths h
            JOIN books b ON b.book_id = h.book_id
            WHERE h.cluster_id IN ({ph})
            ORDER BY b.tier ASC, b.authority_weight DESC, h.id ASC
        """
        for pr in conn.execute(sql, chunk).fetchall():
            pd = dict(pr)
            by_cid[pd["cluster_id"]].append(pd)

    for r in rows:
        cid = r.get("cluster_id")
        if not cid or cid not in by_cid:
            r["cluster_peers"] = []
            r["cluster_has_marfu_mawquf_conflict"] = False
            continue
        all_members = by_cid[cid]
        has_prop = any(m["narration_type"] in PROPHETIC_TYPES for m in all_members)
        has_athar = any(m["narration_type"] in ("mawquf", "maqtu") for m in all_members)
        r["cluster_peers"] = [m for m in all_members if m["hadith_id"] != r.get("hadith_id")]
        r["cluster_has_marfu_mawquf_conflict"] = bool(has_prop and has_athar)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _safe_slug(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", (name or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("_")
    return cleaned or "البحث"


# =============================================================================
# Core Query Functions (callable both by CLI & Python tests)
# =============================================================================

def get_db_stats(db_path: Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    conn = open_readonly(db_path)
    try:
        books = [
            dict(r)
            for r in conn.execute(
                "SELECT book_id, slug, tier, authority_weight, name_ar, edition_ar, hadith_count, citation_count "
                "FROM books ORDER BY tier ASC, book_id ASC"
            ).fetchall()
        ]
        dropped_by_book = dict(
            conn.execute("SELECT book_id, COUNT(*) FROM dropped_hadiths GROUP BY book_id").fetchall()
        )
        rescued_by_book = dict(
            conn.execute(
                "SELECT book_id, COUNT(*) FROM dropped_hadiths WHERE rescued_into_hadith_id IS NOT NULL GROUP BY book_id"
            ).fetchall()
        )
        for b in books:
            bid = b["book_id"]
            b["dropped_count"] = dropped_by_book.get(bid, 0)
            b["rescued_count"] = rescued_by_book.get(bid, 0)

        grades = dict(conn.execute("SELECT grade_tier, COUNT(*) FROM hadiths GROUP BY grade_tier").fetchall())
        types = dict(conn.execute("SELECT narration_type, COUNT(*) FROM hadiths GROUP BY narration_type").fetchall())
        clusters_count = conn.execute(
            "SELECT COUNT(DISTINCT cluster_id) FROM hadiths WHERE cluster_id IS NOT NULL"
        ).fetchone()[0]
        clustered_rows = conn.execute(
            "SELECT COUNT(*) FROM hadiths WHERE cluster_id IS NOT NULL"
        ).fetchone()[0]
        marfu_mawquf_clusters = conn.execute(
            """
            SELECT COUNT(*) FROM (
                SELECT cluster_id FROM hadiths
                WHERE cluster_id IS NOT NULL
                GROUP BY cluster_id
                HAVING SUM(CASE WHEN narration_type IN ('marfu','qudsi','muallaq') THEN 1 ELSE 0 END) > 0
                   AND SUM(CASE WHEN narration_type IN ('mawquf','maqtu') THEN 1 ELSE 0 END) > 0
            )
            """
        ).fetchone()[0]
        dorar_cached = conn.execute("SELECT COUNT(*) FROM dorar_cache").fetchone()[0]
        meta = dict(conn.execute("SELECT key, value FROM build_metadata").fetchall())
        total_hadiths = sum(b["hadith_count"] for b in books)
        total_citations = sum(b["citation_count"] for b in books)
        total_dropped = sum(dropped_by_book.values())
        total_rescued = sum(rescued_by_book.values())

        return {
            "db_path": str(db_path),
            "db_size_mb": round(db_path.stat().st_size / (1024 * 1024), 2),
            "books_count": len(books),
            "hadiths_count": total_hadiths,
            "citations_count": total_citations,
            "dropped_count": total_dropped,
            "rescued_dropped_count": total_rescued,
            "clusters_count": clusters_count,
            "clustered_rows_count": clustered_rows,
            "marfu_mawquf_clusters_count": marfu_mawquf_clusters,
            "dorar_cache_count": dorar_cached,
            "grades": grades,
            "narration_types": types,
            "build_metadata": meta,
            "books": books,
        }
    finally:
        conn.close()


def search_hadiths(
    raw_query: str,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    tiers: list[int] | None = None,
    grades: list[str] | None = None,
    include_mawquf: bool = False,
    include_maqtu: bool = False,
    expand_clusters: bool = False,
    limit: int = 30,
    offset: int = 0,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    fts_query = build_safe_fts_query(raw_query)
    use_tiers = [t for t in (tiers or list(VALID_TIERS)) if t in VALID_TIERS] or list(VALID_TIERS)
    use_grades = [g for g in (grades or list(VALID_GRADES)) if g in VALID_GRADES] or list(VALID_GRADES)

    tier_ph = ",".join("?" for _ in use_tiers)
    grade_ph = ",".join("?" for _ in use_grades)

    sql = f"""
        WITH fts_matches AS (
            SELECT
                rowid                             AS hadith_id,
                bm25(hadiths_fts, 10.0, 2.0, 1.0) AS bm25_score
            FROM hadiths_fts
            WHERE hadiths_fts MATCH ?
        )
        SELECT
            h.id                      AS hadith_id,
            h.book_id                 AS book_id,
            b.name_ar                 AS book_name,
            b.edition_ar              AS edition_ar,
            b.tier                    AS tier,
            b.authority_weight        AS authority_weight,
            h.vol                     AS vol,
            h.page_num                AS page_num,
            h.hadith_num              AS hadith_num,
            h.chapter_ar              AS chapter_ar,
            h.sahabi_name             AS sahabi_name,
            h.matn_original           AS matn_original,
            h.grade_tier              AS grade_tier,
            h.grade_authenticated_by  AS grade_authenticated_by,
            h.grade_weakened_by       AS grade_weakened_by,
            h.grade_note_ar           AS grade_note_ar,
            h.narration_type          AS narration_type,
            h.takhrij_other_sources   AS takhrij_other_sources,
            h.ziyadat_json            AS ziyadat_json,
            h.cluster_id              AS cluster_id,
            m.bm25_score              AS bm25_score
        FROM fts_matches m
        JOIN hadiths h ON h.id = m.hadith_id
        JOIN books b   ON b.book_id = h.book_id
        WHERE b.tier IN ({tier_ph})
          AND h.grade_tier IN ({grade_ph})
          AND (
              h.narration_type IN ('marfu', 'qudsi', 'muallaq')
              OR (? = 1 AND h.narration_type = 'mawquf')
              OR (? = 1 AND h.narration_type = 'maqtu')
          )
        ORDER BY b.tier ASC, m.bm25_score ASC
        LIMIT ? OFFSET ?
    """
    params: list[Any] = [fts_query, *use_tiers, *use_grades, int(include_mawquf), int(include_maqtu), limit, offset]
    conn = open_readonly(db_path)
    try:
        rows = [_parse_row(r) for r in conn.execute(sql, params).fetchall()]
        if expand_clusters:
            _attach_cluster_peers(conn, rows)
    finally:
        conn.close()

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "query": raw_query,
        "fts_query": fts_query,
        "tiers": use_tiers,
        "grades": use_grades,
        "include_mawquf": include_mawquf,
        "include_maqtu": include_maqtu,
        "expand_clusters": expand_clusters,
        "total_returned": len(rows),
        "elapsed_ms": elapsed_ms,
        "results": rows,
    }


def fetch_cluster(cluster_id: str, *, db_path: Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    cid = (cluster_id or "").strip()
    if not cid:
        raise ValueError("cluster_id is required")
    conn = open_readonly(db_path)
    try:
        sql = """
            SELECT
                h.id AS hadith_id, h.book_id, b.name_ar AS book_name, b.edition_ar, b.tier,
                h.vol, h.page_num, h.hadith_num, h.chapter_ar, h.sahabi_name,
                h.matn_original, h.grade_tier, h.grade_authenticated_by, h.grade_weakened_by,
                h.grade_note_ar, h.narration_type, h.takhrij_other_sources, h.cluster_id
            FROM hadiths h
            JOIN books b ON b.book_id = h.book_id
            WHERE h.cluster_id = ?
            ORDER BY b.tier ASC, b.authority_weight DESC, h.id ASC
        """
        members = [_parse_row(r) for r in conn.execute(sql, (cid,)).fetchall()]
    finally:
        conn.close()

    has_prop = any(m["narration_type"] in PROPHETIC_TYPES for m in members)
    has_athar = any(m["narration_type"] in ("mawquf", "maqtu") for m in members)
    is_conflict = bool(has_prop and has_athar)
    return {
        "cluster_id": cid,
        "member_count": len(members),
        "has_marfu_mawquf_conflict": is_conflict,
        "cluster_kind": "تعارض رفع ووقف" if is_conflict else "زيادات لفظية مستقلة",
        "members": members,
    }


def _normalize_queries_spec(raw: Any) -> list[tuple[str, str]]:
    """Parse flexible queries.json into a list of (query_term, axis_label)."""
    pairs: list[tuple[str, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                pairs.append((item.strip(), ""))
            elif isinstance(item, dict):
                term = (item.get("term") or item.get("query") or "").strip()
                axis = (item.get("axis") or item.get("category") or "").strip()
                if term:
                    pairs.append((term, axis))
    elif isinstance(raw, dict):
        if isinstance(raw.get("axes"), dict):
            for axis_name, terms in raw["axes"].items():
                if isinstance(terms, list):
                    for t in terms:
                        if isinstance(t, str) and t.strip():
                            pairs.append((t.strip(), str(axis_name).strip()))
        if isinstance(raw.get("queries"), list):
            pairs.extend(_normalize_queries_spec(raw["queries"]))
    return pairs


def batch_extract(
    queries_path: Path,
    out_dir: Path,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    tiers: list[int] | None = None,
    grades: list[str] | None = None,
    include_mawquf: bool = False,
    include_maqtu: bool = False,
    expand_clusters: bool = False,
    shard_size: int = 50,
    per_query_limit: int = 500,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    raw_spec = json.loads(queries_path.read_text(encoding="utf-8"))
    term_axis_pairs = _normalize_queries_spec(raw_spec)
    if not term_axis_pairs:
        raise ValueError(f"No valid query terms found in {queries_path}")

    use_tiers = [t for t in (tiers or list(VALID_TIERS)) if t in VALID_TIERS] or list(VALID_TIERS)
    use_grades = [g for g in (grades or list(VALID_GRADES)) if g in VALID_GRADES] or list(VALID_GRADES)
    tier_ph = ",".join("?" for _ in use_tiers)
    grade_ph = ",".join("?" for _ in use_grades)

    sql = f"""
        WITH fts_matches AS (
            SELECT
                rowid                             AS hadith_id,
                bm25(hadiths_fts, 10.0, 2.0, 1.0) AS bm25_score
            FROM hadiths_fts
            WHERE hadiths_fts MATCH ?
        )
        SELECT
            h.id                      AS hadith_id,
            h.book_id                 AS book_id,
            b.name_ar                 AS book_name,
            b.edition_ar              AS edition_ar,
            b.tier                    AS tier,
            b.authority_weight        AS authority_weight,
            h.vol                     AS vol,
            h.page_num                AS page_num,
            h.hadith_num              AS hadith_num,
            h.chapter_ar              AS chapter_ar,
            h.sahabi_name             AS sahabi_name,
            h.matn_original           AS matn_original,
            h.grade_tier              AS grade_tier,
            h.grade_authenticated_by  AS grade_authenticated_by,
            h.grade_weakened_by       AS grade_weakened_by,
            h.grade_note_ar           AS grade_note_ar,
            h.narration_type          AS narration_type,
            h.takhrij_other_sources   AS takhrij_other_sources,
            h.ziyadat_json            AS ziyadat_json,
            h.cluster_id              AS cluster_id,
            m.bm25_score              AS bm25_score
        FROM fts_matches m
        JOIN hadiths h ON h.id = m.hadith_id
        JOIN books b   ON b.book_id = h.book_id
        WHERE b.tier IN ({tier_ph})
          AND h.grade_tier IN ({grade_ph})
          AND (
              h.narration_type IN ('marfu', 'qudsi', 'muallaq')
              OR (? = 1 AND h.narration_type = 'mawquf')
              OR (? = 1 AND h.narration_type = 'maqtu')
          )
        ORDER BY b.tier ASC, m.bm25_score ASC
        LIMIT ?
    """

    merged: dict[int, dict[str, Any]] = {}
    per_term_hits: dict[str, int] = {}
    raw_hits_total = 0

    conn = open_readonly(db_path)
    try:
        for term, axis in term_axis_pairs:
            fts_q = build_safe_fts_query(term)
            params: list[Any] = [
                fts_q,
                *use_tiers,
                *use_grades,
                int(include_mawquf),
                int(include_maqtu),
                per_query_limit,
            ]
            rows = [_parse_row(r) for r in conn.execute(sql, params).fetchall()]
            per_term_hits[term] = len(rows)
            raw_hits_total += len(rows)
            for row in rows:
                hid = int(row["hadith_id"])
                existing = merged.get(hid)
                if existing is None:
                    row["matched_terms"] = [term]
                    row["matched_axes"] = [axis] if axis else []
                    merged[hid] = row
                else:
                    if term not in existing["matched_terms"]:
                        existing["matched_terms"].append(term)
                    if axis and axis not in existing["matched_axes"]:
                        existing["matched_axes"].append(axis)
                    if row["bm25_score"] < existing["bm25_score"]:
                        existing["bm25_score"] = row["bm25_score"]

        ordered = sorted(
            merged.values(),
            key=lambda x: (x["tier"], -int(x.get("authority_weight") or 0), x["bm25_score"], x["hadith_id"]),
        )
        if expand_clusters:
            _attach_cluster_peers(conn, ordered)
    finally:
        conn.close()

    out_dir.mkdir(parents=True, exist_ok=True)
    shards_dir = out_dir / "shards"
    shards_dir.mkdir(parents=True, exist_ok=True)
    # Clean stale shard files from earlier runs in same work dir
    for old_sh in shards_dir.glob("shard_*.json"):
        old_sh.unlink()

    _atomic_write_text(
        out_dir / "all_extracted.json",
        json.dumps({"total": len(ordered), "hadiths": ordered}, ensure_ascii=False, indent=2),
    )

    shard_size = max(1, int(shard_size))
    shard_files: list[str] = []
    for idx in range(0, len(ordered), shard_size):
        sh_num = (idx // shard_size) + 1
        sh_path = shards_dir / f"shard_{sh_num:02d}.json"
        chunk = ordered[idx : idx + shard_size]
        _atomic_write_text(
            sh_path,
            json.dumps({"shard": sh_num, "count": len(chunk), "hadiths": chunk}, ensure_ascii=False, indent=2),
        )
        shard_files.append(sh_path.name)

    stats = {
        "queries_count": len(term_axis_pairs),
        "raw_hits_total": raw_hits_total,
        "unique_hadiths": len(ordered),
        "shard_size": shard_size,
        "shards_count": len(shard_files),
        "shard_files": shard_files,
        "by_book": dict(Counter(r["book_name"] for r in ordered)),
        "by_grade": dict(Counter(r["grade_tier"] for r in ordered)),
        "by_type": dict(Counter(r["narration_type"] for r in ordered)),
        "per_term_hits": per_term_hits,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
    _atomic_write_text(out_dir / "extraction_stats.json", json.dumps(stats, ensure_ascii=False, indent=2))
    return stats


def _md_inline(text: str) -> str:
    s = html.escape(text)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    return s


def _simple_markdown_to_html(md_text: str) -> str:
    """Pure-stdlib Markdown renderer for the generated index page (headings, tables, lists, blockquotes, hr)."""
    lines = md_text.splitlines()
    out: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        ln = lines[i].rstrip()
        if not ln.strip():
            i += 1
            continue
        if ln.strip() == "---":
            out.append("<hr>")
            i += 1
            continue
        if ln.startswith("### "):
            out.append(f"<h3>{_md_inline(ln[4:].strip())}</h3>")
            i += 1
            continue
        if ln.startswith("## "):
            out.append(f"<h2>{_md_inline(ln[3:].strip())}</h2>")
            i += 1
            continue
        if ln.startswith("# "):
            out.append(f"<h1>{_md_inline(ln[2:].strip())}</h1>")
            i += 1
            continue
        if ln.startswith("> "):
            bq_lines: list[str] = []
            while i < n and lines[i].startswith("> "):
                bq_lines.append(_md_inline(lines[i][2:].strip()))
                i += 1
            out.append("<blockquote><p>" + "<br>".join(bq_lines) + "</p></blockquote>")
            continue
        if ln.startswith("|") and i + 1 < n and lines[i + 1].lstrip().startswith("|") and "---" in lines[i + 1]:
            headers = [c.strip() for c in ln.strip("|").split("|")]
            i += 2
            body_rows: list[list[str]] = []
            while i < n and lines[i].lstrip().startswith("|"):
                body_rows.append([c.strip() for c in lines[i].strip("|").split("|")])
                i += 1
            thead = "<thead><tr>" + "".join(f"<th>{_md_inline(h)}</th>" for h in headers) + "</tr></thead>"
            tbody = "<tbody>" + "".join(
                "<tr>" + "".join(f"<td>{_md_inline(c)}</td>" for c in r) + "</tr>" for r in body_rows
            ) + "</tbody>"
            out.append(f"<table>{thead}{tbody}</table>")
            continue
        if ln.startswith("- "):
            items: list[str] = []
            while i < n and lines[i].startswith("- "):
                items.append(f"<li>{_md_inline(lines[i][2:].strip())}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue
        out.append(f"<p>{_md_inline(ln)}</p>")
        i += 1
    return "\n".join(out)


def compile_encyclopedia(
    data_path: Path,
    meta_path: Path | None,
    out_dir: Path,
    *,
    template_path: Path = DEFAULT_HTML_TEMPLATE,
    db_path: Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    raw_data = json.loads(data_path.read_text(encoding="utf-8"))
    if isinstance(raw_data, list):
        hadiths = raw_data
    elif isinstance(raw_data, dict):
        hadiths = raw_data.get("hadiths") or raw_data.get("results") or []
    else:
        raise ValueError("Unsupported data JSON format")

    meta = json.loads(meta_path.read_text(encoding="utf-8")) if (meta_path and meta_path.exists()) else {}
    topic = (meta.get("topic") or meta.get("title") or "بحث في السنة النبوية").strip()
    slug = _safe_slug(meta.get("slug") or topic)
    icon = (meta.get("icon") or "📜").strip()
    description = (
        meta.get("description")
        or f"موسوعة حديثية محقَّقة مستخرجة من قاعدة البيانات الصافية `data/sunnah.db` (الكتب الـ 14 المعتمدة)."
    ).strip()

    # Auto-enrich cluster_peers from data/sunnah.db if cluster_id is present and peers not already attached
    needs_peers = any(h.get("cluster_id") and "cluster_peers" not in h for h in hadiths)
    if needs_peers and db_path.exists():
        conn = open_readonly(db_path)
        try:
            _attach_cluster_peers(conn, hadiths)
        finally:
            conn.close()

    # Sort deterministically by tier -> book_id -> hadith_num_int -> hadith_id
    def _sort_key(h: dict[str, Any]) -> tuple[int, int, int, int]:
        hn = str(h.get("hadith_num") or "")
        m = re.match(r"^(\d+)", hn)
        hni = int(m.group(1)) if m else 9999999
        return (int(h.get("tier") or 9), int(h.get("book_id") or 0), hni, int(h.get("hadith_id") or 0))

    hadiths_sorted = sorted(hadiths, key=_sort_key)

    book_counts = Counter(h.get("book_name") or str(h.get("book_id")) for h in hadiths_sorted)
    grade_counts = Counter(h.get("grade_tier") or "unknown" for h in hadiths_sorted)
    type_counts = Counter(h.get("narration_type") or "marfu" for h in hadiths_sorted)
    cluster_rows = sum(1 for h in hadiths_sorted if h.get("cluster_id"))
    conflict_rows = sum(1 for h in hadiths_sorted if h.get("cluster_has_marfu_mawquf_conflict"))

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    enc_md_name = f"موسوعة_{slug}_الشاملة.md"
    json_name = f"بيانات_{slug}.json"
    html_name = f"موسوعة_وفهرس_{slug}.html"
    idx_md_name = "فهرس_ودليل_البحث.md"

    # 1. Build فهرس_ودليل_البحث.md
    idx_lines: list[str] = [
        f"# دليل وفهرس {topic}",
        "",
        f"> {description}",
        f"> تاريخ التوليد: `{now_utc}` | المصدر: قاعدة البيانات المحلية الصافية `data/sunnah.db` (الكتب الـ 14 المعتمدة)",
        "",
        "---",
        "",
        "## 1. بطاقة الإحصاء العام",
        f"- **إجمالي المتون الفريدة في هذا البحث:** **{len(hadiths_sorted):,}** حديثاً/أثراً (بلا سلاسل أسانيد، بلا مكرر مطابق، وبلا ضعيف متفق عليه).",
        f"- **توزيع الدرجات:** صحيح: **{grade_counts.get('sahih', 0):,}** | حسن: **{grade_counts.get('hasan', 0):,}** | مختلف فيه (الحكم للباحث): **{grade_counts.get('mukhtalaf', 0):,}** | غير محكوم (`unknown`): **{grade_counts.get('unknown', 0):,}**.",
        f"- **توزيع الأنواع:** مرفوع: `{type_counts.get('marfu', 0):,}` | قدسي: `{type_counts.get('qudsi', 0):,}` | معلق: `{type_counts.get('muallaq', 0):,}` | موقوف: `{type_counts.get('mawquf', 0):,}` | مقطوع: `{type_counts.get('maqtu', 0):,}`.",
        f"- **الروايات المرتبطة بعناقيد (`cluster_id`):** **{cluster_rows:,}** (منها **{conflict_rows:,}** تحوي تعارض رفع ووقف).",
        "",
        "---",
        "",
        "## 2. توزيع الأحاديث حسب الكتب",
        "",
        "| # | الكتاب | عدد المتون الفريدة | النسبة |",
        "| ---: | --- | ---: | ---: |",
    ]
    for rank, (bname, cnt) in enumerate(book_counts.most_common(), start=1):
        pct = cnt * 100.0 / max(1, len(hadiths_sorted))
        idx_lines.append(f"| {rank} | **{bname}** | **{cnt:,}** | `{pct:.1f}%` |")
    idx_lines.append(f"| — | **الإجمالي** | **{len(hadiths_sorted):,}** | `100.0%` |")

    if meta.get("lexicon"):
        idx_lines.extend(["", "---", "", "## 3. معجم الألفاظ والمحاور", ""])
        for entry in meta["lexicon"]:
            idx_lines.append(f"- {entry}")
    elif meta.get("axes"):
        idx_lines.extend(["", "---", "", "## 3. المحاور الموضوعية", ""])
        for ax in meta["axes"]:
            idx_lines.append(f"- **{ax}**")

    idx_lines.extend(
        [
            "",
            "---",
            "",
            "## ملفات مجلد البحث",
            f"- **`{enc_md_name}`:** النص التوثيقي الشامل لجميع المتون والمواطن والأحكام والتخريج والعناقيد.",
            f"- **`{json_name}`:** البيانات المهيكلة الكاملة بصيغة `JSON`.",
            f"- **`{html_name}`:** النسخة التفاعلية العربية أوفلاين بالفلاتر والبحث اللحظي.",
        ]
    )
    index_md = "\n".join(idx_lines)

    # 2. Build موسوعة_<slug>_الشاملة.md
    enc_lines: list[str] = [
        f"# موسوعة {topic} الشاملة",
        "",
        f"> **عدد المتون الفريدة:** `{len(hadiths_sorted):,}` | **المصدر:** `data/sunnah.db` (الكتب الـ 14 المعتمدة)",
        "",
    ]
    current_book = None
    for seq, h in enumerate(hadiths_sorted, start=1):
        bname = h.get("book_name") or str(h.get("book_id"))
        if bname != current_book:
            current_book = bname
            enc_lines.extend(["---", "", f"## {bname} (الطبقة {h.get('tier', 1)})", ""])

        loc = _format_loc(h)
        g = h.get("grade_tier") or "unknown"
        nt = h.get("narration_type") or "marfu"
        enc_lines.append(f"### {seq}. [{bname} — {loc}] ({GRADE_AR.get(g, g)} | {TYPE_AR.get(nt, nt)})")
        if h.get("chapter_ar"):
            enc_lines.append(f"- **الباب:** {h['chapter_ar']}")
        if h.get("edition_ar"):
            enc_lines.append(f"- **الطبعة:** {h['edition_ar']}")
        if h.get("sahabi_name"):
            enc_lines.append(f"- **الصحابي / القائل:** {h['sahabi_name']}")
        enc_lines.append(f"\n> {h.get('matn_original', '')}\n")

        if g == "mukhtalaf":
            enc_lines.append(f"- **من صحّحه / حسّنه:** {h.get('grade_authenticated_by') or '—'}")
            enc_lines.append(f"- **ممن ضعّفه (بحد أقصى 3):** {h.get('grade_weakened_by') or '—'}")
            enc_lines.append("- **تنبيه علمي:** مختلف فيه — يُترك الترجيح النهائي للباحث.")
        elif g == "unknown":
            enc_lines.append("- **الحكم:** غير محكوم في المصادر الـ 14 (يُتحقق عند الطلب عبر `dorar_check.py`).")
        else:
            enc_lines.append(f"- **مصدر الحكم:** {h.get('grade_authenticated_by') or '—'}")

        if h.get("grade_note_ar"):
            enc_lines.append(f"- **ملاحظة الحكم:** {h['grade_note_ar']}")
        if h.get("explanation_ar"):
            enc_lines.append(f"- **البيان:** {h['explanation_ar']}")

        takhrij = h.get("takhrij_other_sources") or []
        if takhrij:
            enc_lines.append(f"- **مواضع التخريج المدمجة ({len(takhrij)}):**")
            for c in takhrij:
                cloc = _format_loc(c)
                rel = c.get("relation") or "مطابق"
                wit = f" — شاهد: {c['sahabi_name']}" if c.get("sahabi_name") else ""
                enc_lines.append(f"  - [{rel}] {c.get('book_name', '')} ({cloc}) — {c.get('grade_short', '')}{wit}")

        peers = h.get("cluster_peers") or []
        if peers:
            conflict_tag = " — ⚠️ تعارض رفع ووقف" if h.get("cluster_has_marfu_mawquf_conflict") else ""
            enc_lines.append(f"- **روايات شقيقة في العنقود `{h.get('cluster_id')}` ({len(peers)}{conflict_tag}):**")
            for p in peers:
                ploc = _format_loc(p)
                enc_lines.append(
                    f"  - **{p.get('book_name', '')}** ({ploc} | {GRADE_AR.get(p.get('grade_tier',''), '')} | "
                    f"{TYPE_AR.get(p.get('narration_type',''), '')}): «{p.get('matn_original', '')[:220]}»"
                )
        enc_lines.append("")

    encyclopedia_md = "\n".join(enc_lines)

    # 3. Build structured JSON payload
    payload = {
        "meta": {
            "topic": topic,
            "slug": slug,
            "icon": icon,
            "description": description,
            "generated_at_utc": now_utc,
            "total_hadiths": len(hadiths_sorted),
        },
        "stats": {
            "by_book": dict(book_counts),
            "by_grade": dict(grade_counts),
            "by_type": dict(type_counts),
            "clustered_rows": cluster_rows,
            "marfu_mawquf_conflict_rows": conflict_rows,
        },
        "hadiths": hadiths_sorted,
    }
    json_text = json.dumps(payload, ensure_ascii=False, indent=2)

    # 4. Render interactive HTML from template
    tpl_text = template_path.read_text(encoding="utf-8")
    subtitle = f"{len(hadiths_sorted):,} متناً فريداً موثقاً من الكتب الـ 14 المعتمدة (دون أسانيد ولا مكرر ولا ضعيف متفق عليه)"
    safe_embedded_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html_out = (
        tpl_text.replace("__TITLE__", html.escape(f"موسوعة وفهرس {topic}"))
        .replace("__SUBTITLE__", html.escape(subtitle))
        .replace("__ICON__", html.escape(icon))
        .replace("__INDEX_HTML__", _simple_markdown_to_html(index_md))
        .replace("__DATA_JSON__", safe_embedded_json)
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(out_dir / idx_md_name, index_md)
    _atomic_write_text(out_dir / enc_md_name, encyclopedia_md)
    _atomic_write_text(out_dir / json_name, json_text)
    _atomic_write_text(out_dir / html_name, html_out)

    return {
        "out_dir": str(out_dir),
        "total_hadiths": len(hadiths_sorted),
        "files": [idx_md_name, enc_md_name, json_name, html_name],
    }


def audit_research_dir(
    research_dir: Path,
    *,
    allow_maqtu: bool = False,
    allow_mawquf: bool = False,
    db_path: Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    idx_path = research_dir / "فهرس_ودليل_البحث.md"
    enc_files = sorted(research_dir.glob("موسوعة_*_الشاملة.md"))
    json_files = sorted(research_dir.glob("بيانات_*.json"))
    html_files = sorted(research_dir.glob("موسوعة_وفهرس_*.html"))

    if not idx_path.exists():
        errors.append("Missing فهرس_ودليل_البحث.md")
    if not enc_files:
        errors.append("Missing موسوعة_*_الشاملة.md")
    if not json_files:
        errors.append("Missing بيانات_*.json")
    if not html_files:
        errors.append("Missing موسوعة_وفهرس_*.html")

    if errors:
        return {"passed": False, "errors": errors, "warnings": warnings}

    enc_md = enc_files[0].read_text(encoding="utf-8")
    data_payload = json.loads(json_files[0].read_text(encoding="utf-8"))
    html_txt = html_files[0].read_text(encoding="utf-8")

    hadiths = data_payload.get("hadiths") if isinstance(data_payload, dict) else data_payload
    if not isinstance(hadiths, list):
        errors.append("Invalid JSON structure: expected list in 'hadiths'")
        return {"passed": False, "errors": errors, "warnings": warnings}

    json_count = len(hadiths)
    md_heading_count = len(re.findall(r"^### \d+\.\s", enc_md, re.MULTILINE))
    if md_heading_count != json_count:
        errors.append(f"Count mismatch: JSON has {json_count} hadiths, Markdown has {md_heading_count} headings")

    # Verify embedded JSON inside HTML & absence of unreplaced template placeholders
    for tok in ("__TITLE__", "__SUBTITLE__", "__INDEX_HTML__", "__DATA_JSON__"):
        if tok in html_txt:
            errors.append(f"Unreplaced template placeholder in HTML: {tok}")

    m_embed = re.search(
        r'<script\s+id="sunnah-data"\s+type="application/json">(.*?)</script>', html_txt, re.DOTALL
    )
    html_count = -1
    if not m_embed:
        errors.append("Missing embedded <script id='sunnah-data'> JSON block in HTML")
    else:
        try:
            embed_obj = json.loads(m_embed.group(1))
            html_count = len(embed_obj.get("hadiths") or [])
            if html_count != json_count:
                errors.append(f"Count mismatch: JSON has {json_count}, HTML embedded JSON has {html_count}")
        except Exception as exc:
            errors.append(f"Corrupt embedded JSON in HTML: {exc}")

    # Validate every hadith row against scholarly rules
    missing_fields = 0
    invalid_grades = 0
    bad_mukhtalaf = 0
    unwanted_maqtu = 0
    unwanted_mawquf = 0
    hadith_ids_to_check: set[int] = set()

    for h in hadiths:
        if not (h.get("matn_original") or "").strip() or not (h.get("book_name") or "").strip():
            missing_fields += 1
        if not (h.get("vol") or h.get("page_num") or h.get("hadith_num")):
            missing_fields += 1
        g = h.get("grade_tier")
        if g not in VALID_GRADES:
            invalid_grades += 1
        if g == "mukhtalaf":
            auth = (h.get("grade_authenticated_by") or "").strip()
            weaks = [w.strip() for w in (h.get("grade_weakened_by") or "").split("؛") if w.strip()]
            if not auth or not (1 <= len(weaks) <= 3):
                bad_mukhtalaf += 1
        nt = h.get("narration_type") or "marfu"
        if nt == "maqtu" and not allow_maqtu:
            unwanted_maqtu += 1
        if nt == "mawquf" and not allow_mawquf:
            unwanted_mawquf += 1
        if h.get("hadith_id") is not None:
            hadith_ids_to_check.add(int(h["hadith_id"]))

    if missing_fields:
        errors.append(f"{missing_fields} hadiths missing required text/book/location metadata")
    if invalid_grades:
        errors.append(f"{invalid_grades} hadiths have invalid grade_tier (outside sahih/hasan/mukhtalaf/unknown)")
    if bad_mukhtalaf:
        errors.append(f"{bad_mukhtalaf} mukhtalaf hadiths violate (authenticator + 1..3 weakeners) rule")
    if unwanted_maqtu:
        errors.append(f"{unwanted_maqtu} maqtu narrations leaked without --allow-maqtu")
    if unwanted_mawquf:
        errors.append(f"{unwanted_mawquf} mawquf narrations leaked without --allow-mawquf")

    # Anti-hallucination check: verify every hadith_id exists in data/sunnah.db
    fabricated_ids = 0
    if hadith_ids_to_check and db_path.exists():
        conn = open_readonly(db_path)
        try:
            id_list = sorted(hadith_ids_to_check)
            found: set[int] = set()
            for start in range(0, len(id_list), 400):
                chunk = id_list[start : start + 400]
                ph = ",".join("?" for _ in chunk)
                for (hid,) in conn.execute(f"SELECT id FROM hadiths WHERE id IN ({ph})", chunk).fetchall():
                    found.add(int(hid))
            fabricated_ids = len(hadith_ids_to_check - found)
        finally:
            conn.close()
    if fabricated_ids:
        errors.append(f"{fabricated_ids} hadith_id entries do not exist in data/sunnah.db")

    return {
        "passed": len(errors) == 0,
        "research_dir": str(research_dir),
        "json_count": json_count,
        "md_heading_count": md_heading_count,
        "html_count": html_count,
        "verified_db_ids": len(hadith_ids_to_check) - fabricated_ids,
        "errors": errors,
        "warnings": warnings,
    }


# =============================================================================
# CLI Subcommand Handlers
# =============================================================================

def _parse_int_csv(val: str) -> list[int]:
    return [int(x.strip()) for x in val.split(",") if x.strip()]


def _parse_str_csv(val: str) -> list[str]:
    return [x.strip() for x in val.split(",") if x.strip()]


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        prog="sunnah_cli.py",
        description="Fast offline Sunnah scientific research CLI over data/sunnah.db (WAL + FTS5).",
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Path to data/sunnah.db")
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. stats
    p_stats = sub.add_parser("stats", help="Show corpus, grade, narration type, cluster, and quarantine stats.")
    p_stats.add_argument("--json", action="store_true", dest="as_json", help="Print full JSON output.")

    # 2. search
    p_search = sub.add_parser("search", help="Instant FTS5 + BM25 search across data/sunnah.db.")
    p_search.add_argument("query", help="Arabic keyword query (supports OR/AND/NOT, quotes, prefix*).")
    p_search.add_argument("--tiers", default="1,2,3", help="Comma-separated tiers (e.g. 1,2).")
    p_search.add_argument("--grades", default="sahih,hasan,mukhtalaf,unknown", help="Comma-separated grade tiers.")
    p_search.add_argument("--include-mawquf", action="store_true", help="Include mawquf narrations.")
    p_search.add_argument("--include-maqtu", action="store_true", help="Include maqtu narrations.")
    p_search.add_argument("--expand-clusters", action="store_true", help="Attach sibling narrations in same cluster_id.")
    p_search.add_argument("--limit", type=int, default=30)
    p_search.add_argument("--offset", type=int, default=0)
    p_search.add_argument("--out", type=Path, default=None, help="Write full UTF-8 JSON results to file.")
    p_search.add_argument("--json", action="store_true", dest="as_json", help="Print JSON to stdout.")

    # 3. cluster
    p_cl = sub.add_parser("cluster", help="Inspect all narrations linked under a specific cluster_id.")
    p_cl.add_argument("cluster_id", help="Global cluster ID (e.g. gc_04374).")
    p_cl.add_argument("--out", type=Path, default=None, help="Write full JSON output to file.")
    p_cl.add_argument("--json", action="store_true", dest="as_json")

    # 4. batch-extract
    p_bx = sub.add_parser("batch-extract", help="Run multiple queries, deduplicate, and shard for parallel review.")
    p_bx.add_argument("--queries", type=Path, required=True, help="Path to queries.json.")
    p_bx.add_argument("--out", type=Path, required=True, help="Work output directory (creates shards/ + stats).")
    p_bx.add_argument("--tiers", default="1,2,3")
    p_bx.add_argument("--grades", default="sahih,hasan,mukhtalaf,unknown")
    p_bx.add_argument("--include-mawquf", action="store_true")
    p_bx.add_argument("--include-maqtu", action="store_true")
    p_bx.add_argument("--expand-clusters", action="store_true")
    p_bx.add_argument("--shard-size", type=int, default=50)
    p_bx.add_argument("--per-query-limit", type=int, default=500)

    # 5. compile
    p_cmp = sub.add_parser("compile", help="Compile MD index, MD encyclopedia, JSON, and interactive HTML.")
    p_cmp.add_argument("--data", type=Path, required=True, help="Path to extracted/verified JSON data.")
    p_cmp.add_argument("--meta", type=Path, default=None, help="Optional meta.json (topic, slug, icon, lexicon).")
    p_cmp.add_argument("--out", type=Path, required=True, help="Target research output directory.")
    p_cmp.add_argument("--template", type=Path, default=DEFAULT_HTML_TEMPLATE)

    # 6. audit
    p_aud = sub.add_parser("audit", help="Audit compiled research directory for count parity & scholarly compliance.")
    p_aud.add_argument("--dir", type=Path, required=True, dest="research_dir")
    p_aud.add_argument("--allow-maqtu", action="store_true")
    p_aud.add_argument("--allow-mawquf", action="store_true")
    p_aud.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args(argv)

    if args.command == "stats":
        st = get_db_stats(args.db)
        if args.as_json:
            print(json.dumps(st, ensure_ascii=False, indent=2))
            return 0
        print(
            f"=== Sunnah DB Stats ({st['db_size_mb']} MB | {st['books_count']} books) ===\n"
            f"Hadiths: {st['hadiths_count']:,} | Total Citations: {st['citations_count']:,} | "
            f"Clusters: {st['clusters_count']:,} ({st['clustered_rows_count']:,} rows, {st['marfu_mawquf_clusters_count']:,} marfu/mawquf)\n"
            f"Quarantine (dropped_hadiths): {st['dropped_count']:,} (rescued_linked={st['rescued_dropped_count']:,}) | dorar_cache={st['dorar_cache_count']:,}\n"
            f"Grades: {st['grades']}\n"
            f"Types:  {st['narration_types']}\n"
        )
        print(f"{'T':<3} {'ID':>6}  {'Hadiths':>7}  {'Citations':>9}  {'Dropped':>7}  Book")
        print("-" * 72)
        for b in st["books"]:
            print(
                f"T{b['tier']:<2} {b['book_id']:>6}  {b['hadith_count']:>7,}  {b['citation_count']:>9,}  "
                f"{b['dropped_count']:>7,}  {b['name_ar']}"
            )
        return 0

    if args.command == "search":
        res = search_hadiths(
            args.query,
            db_path=args.db,
            tiers=_parse_int_csv(args.tiers),
            grades=_parse_str_csv(args.grades),
            include_mawquf=args.include_mawquf,
            include_maqtu=args.include_maqtu,
            expand_clusters=args.expand_clusters,
            limit=args.limit,
            offset=args.offset,
        )
        if args.out:
            _atomic_write_text(args.out, json.dumps(res, ensure_ascii=False, indent=2))
            print(
                f"Search OK ({res['elapsed_ms']}ms): {res['total_returned']} hits for [{res['fts_query']}] -> {args.out}"
            )
            return 0
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        print(f"=== Search ({res['elapsed_ms']}ms | {res['total_returned']} hits | FTS: {res['fts_query']}) ===")
        for i, h in enumerate(res["results"], start=1):
            takh_n = len(h.get("takhrij_other_sources") or [])
            peers_n = len(h.get("cluster_peers") or [])
            snip = re.sub(r"\s+", " ", h["matn_original"]).strip()[:100]
            print(
                f"{i:>2}. [id={h['hadith_id']} | T{h['tier']} {h['book_name']} {_format_loc(h)} | "
                f"{h['grade_tier']}/{h['narration_type']} | takh={takh_n} | cl={h.get('cluster_id') or '-'}({peers_n})] {snip}…"
            )
        return 0

    if args.command == "cluster":
        res = fetch_cluster(args.cluster_id, db_path=args.db)
        if args.out:
            _atomic_write_text(args.out, json.dumps(res, ensure_ascii=False, indent=2))
            print(f"Cluster {res['cluster_id']} ({res['cluster_kind']}, {res['member_count']} members) -> {args.out}")
            return 0
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        print(f"=== Cluster {res['cluster_id']} | {res['cluster_kind']} ({res['member_count']} members) ===")
        for i, m in enumerate(res["members"], start=1):
            snip = re.sub(r"\s+", " ", m["matn_original"]).strip()[:115]
            print(
                f"{i:>2}. [id={m['hadith_id']} | T{m['tier']} {m['book_name']} {_format_loc(m)} | "
                f"{m['grade_tier']}/{m['narration_type']} | {m.get('sahabi_name','')}] {snip}…"
            )
        return 0

    if args.command == "batch-extract":
        st = batch_extract(
            args.queries,
            args.out,
            db_path=args.db,
            tiers=_parse_int_csv(args.tiers),
            grades=_parse_str_csv(args.grades),
            include_mawquf=args.include_mawquf,
            include_maqtu=args.include_maqtu,
            expand_clusters=args.expand_clusters,
            shard_size=args.shard_size,
            per_query_limit=args.per_query_limit,
        )
        print(
            f"=== Batch Extract Complete ({st['elapsed_ms']}ms) ===\n"
            f"Queries={st['queries_count']} | RawHits={st['raw_hits_total']:,} | Unique={st['unique_hadiths']:,} | "
            f"Shards={st['shards_count']} (size={st['shard_size']}) -> {args.out}"
        )
        return 0

    if args.command == "compile":
        res = compile_encyclopedia(
            args.data,
            args.meta,
            args.out,
            template_path=args.template,
            db_path=args.db,
        )
        print(
            f"=== Compile Complete ({res['total_hadiths']:,} hadiths) ===\n"
            f"Dir: {res['out_dir']}\nFiles: {', '.join(res['files'])}"
        )
        return 0

    if args.command == "audit":
        res = audit_research_dir(
            args.research_dir,
            allow_maqtu=args.allow_maqtu,
            allow_mawquf=args.allow_mawquf,
            db_path=args.db,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            status = "PASS" if res["passed"] else "FAIL"
            print(
                f"=== Audit {status}: {args.research_dir} ===\n"
                f"Counts: JSON={res.get('json_count')}, MD={res.get('md_heading_count')}, HTML={res.get('html_count')} | "
                f"DB-verified IDs={res.get('verified_db_ids', 0)}"
            )
            for err in res["errors"]:
                print(f"  [ERROR] {err}")
            for warn in res["warnings"]:
                print(f"  [WARN]  {warn}")
        return 0 if res["passed"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
