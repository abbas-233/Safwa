from __future__ import annotations

import concurrent.futures
import json
from pathlib import Path
import re
import sqlite3
import time
import unittest

from scripts.pipeline.common_arabic import ISNAD_LEAK_RE
from scripts.pipeline.common_models import DEFAULT_DB_PATH

DB_PATH = DEFAULT_DB_PATH
RESIDUAL_HTML_RE = re.compile(r"<(?:a|span|hadeeth|s\d+|hr|p|div)\b|&quot;|⦗|⦘|_____", re.IGNORECASE)


def _open_ro(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    return conn


@unittest.skipUnless(DB_PATH.exists(), "data/sunnah.db not built yet — run global_merge_and_build.py first")
class TestSunnahDBGates(unittest.TestCase):
    """Golden Acceptance Gates 1-4 executed directly against the real data/sunnah.db."""

    def test_gate1_wal_integrity_and_16_concurrent_readers(self) -> None:
        conn = _open_ro()
        try:
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            self.assertEqual(str(mode).lower(), "wal")
            integrity = conn.execute("PRAGMA integrity_check;").fetchone()[0]
            self.assertEqual(integrity, "ok")
            meta = dict(conn.execute("SELECT key, value FROM build_metadata").fetchall())
            self.assertEqual(meta.get("books_count"), "14")
            self.assertGreaterEqual(int(meta.get("hadiths_count", "0")), 60000)
        finally:
            conn.close()

        terms = [
            "الاعمال بالنيات",
            "لحوم الابل",
            "السواك",
            "ثلاثا وثلاثين دبر",
            "الصلاه",
            "الزكاه",
            "مبارك الابل",
            "الوضوء",
        ]

        def run_query(i: int) -> tuple[float, int]:
            c = _open_ro()
            try:
                t0 = time.perf_counter()
                rows = c.execute(
                    """
                    WITH fts_matches AS (
                        SELECT rowid AS hadith_id, bm25(hadiths_fts, 10.0, 2.0, 1.0) AS bm25_score
                        FROM hadiths_fts
                        WHERE hadiths_fts MATCH ?
                    )
                    SELECT h.id, h.book_id, b.name_ar, h.grade_tier, h.cluster_id, m.bm25_score
                    FROM fts_matches m
                    JOIN hadiths h ON h.id = m.hadith_id
                    JOIN books b   ON b.book_id = h.book_id
                    ORDER BY b.tier ASC, m.bm25_score ASC
                    LIMIT 10
                    """,
                    (terms[i % len(terms)],),
                ).fetchall()
                dt_ms = (time.perf_counter() - t0) * 1000.0
                return dt_ms, len(rows)
            finally:
                c.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            results = list(pool.map(run_query, range(160)))

        latencies = [dt for dt, _ in results]
        counts = [cnt for _, cnt in results]
        self.assertTrue(all(cnt > 0 for cnt in counts), "Expected non-empty FTS5 hits for every test query")
        avg_ms = sum(latencies) / len(latencies)
        self.assertLess(avg_ms, 50.0, f"Concurrent 16-reader avg latency too slow: {avg_ms:.2f}ms")

    def test_gate2_completeness_cleanliness_narrator_noise_and_quarantine_isolation(self) -> None:
        conn = _open_ro()
        try:
            # 1. All 14 canonical books present & Musnad Ahmad (25794) thoroughly represented
            books = {r["book_id"]: dict(r) for r in conn.execute("SELECT * FROM books").fetchall()}
            self.assertEqual(len(books), 14)
            self.assertIn(25794, books)
            self.assertGreaterEqual(books[25794]["hadith_count"], 15000)
            self.assertGreaterEqual(books[25794]["citation_count"], 24000)

            # 2. Zero invalid grade_tier & zero empty matn_clean
            bad_grades = conn.execute(
                "SELECT COUNT(*) FROM hadiths WHERE grade_tier NOT IN ('sahih','hasan','mukhtalaf','unknown')"
            ).fetchone()[0]
            self.assertEqual(bad_grades, 0)
            empty_matns = conn.execute(
                "SELECT COUNT(*) FROM hadiths WHERE trim(matn_clean) = '' OR trim(matn_original) = ''"
            ).fetchone()[0]
            self.assertEqual(empty_matns, 0)

            # 3. Nasa'i (829) sample completely free of Suyuti / Sindi commentary
            nasai_rows = conn.execute(
                "SELECT matn_original FROM hadiths WHERE book_id = 829 LIMIT 100"
            ).fetchall()
            self.assertEqual(len(nasai_rows), 100)
            for r in nasai_rows:
                self.assertNotIn("قال السيوطي", r["matn_original"])
                self.assertNotIn("قال السندي", r["matn_original"])

            # 4. Zero HTML / entity / footnote separator leaks & zero genuine isnad leaks across ALL 65,143 hadiths
            bad_markup = 0
            bad_isnad_leak = 0
            for r in conn.execute("SELECT book_id, matn_original, matn_clean FROM hadiths"):
                if RESIDUAL_HTML_RE.search(r["matn_original"]) or RESIDUAL_HTML_RE.search(r["matn_clean"]):
                    bad_markup += 1
                # Exclude Bukhari direct-speech Matn quotes inside «...» (e.g. «أخبرني من مر مع النبي ﷺ», «أخبرنا نبينا ﷺ»)
                if not r["matn_original"].lstrip().startswith("«") and ISNAD_LEAK_RE.search(r["matn_clean"][:100]):
                    bad_isnad_leak += 1
            self.assertEqual(bad_markup, 0, f"Found {bad_markup} residual HTML/markup leaks in hadiths")
            self.assertEqual(bad_isnad_leak, 0, f"Found {bad_isnad_leak} isnad leaks in hadiths")

            # 5. Narrator noise check: searching classic isnad transmitters ('قتيبة', 'سفيان', 'قتادة')
            #    must ONLY return genuine Matn occurrences (e.g., Abu Sufyan, Qatadah b. al-Nu'man), NEVER isnads!
            for narrator in ("قتيبه", "سفيان", "قتاده"):
                hits = conn.execute(
                    """
                    SELECT h.matn_clean FROM hadiths_fts f
                    JOIN hadiths h ON h.id = f.rowid
                    WHERE hadiths_fts MATCH ? LIMIT 25
                    """,
                    (narrator,),
                ).fetchall()
                for hr in hits:
                    self.assertIsNone(
                        re.search(rf"^(?:حدثنا|اخبرنا|ثنا|نا)\s+{narrator}\b", hr["matn_clean"]),
                        f"Isnad transmitter leak for {narrator}: {hr['matn_clean'][:80]}",
                    )
            qutaybah_hits = conn.execute(
                "SELECT COUNT(*) FROM hadiths_fts WHERE hadiths_fts MATCH 'قتيبه'"
            ).fetchone()[0]
            # Raw 14-book corpus has 3,500+ 'قتيبة' isnad mentions; stripping removes >97%, leaving only inline wording notes/mutaba'at (<150 = <0.25%)
            self.assertLess(qutaybah_hits, 150, f"Too many Qutaybah hits (possible isnad leak): {qutaybah_hits}")

            # 6. Quarantine table populated, rescued links valid, and completely invisible to hadiths_fts!
            drop_cnt = conn.execute("SELECT COUNT(*) FROM dropped_hadiths").fetchone()[0]
            self.assertGreaterEqual(drop_cnt, 15800)
            rescued_cnt = conn.execute(
                "SELECT COUNT(*) FROM dropped_hadiths WHERE rescued_into_hadith_id IS NOT NULL"
            ).fetchone()[0]
            self.assertGreaterEqual(rescued_cnt, 1500)
            broken_links = conn.execute(
                """
                SELECT COUNT(*) FROM dropped_hadiths d
                WHERE d.rescued_into_hadith_id IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM hadiths h WHERE h.id = d.rescued_into_hadith_id)
                """
            ).fetchone()[0]
            self.assertEqual(broken_links, 0)

            # Verify unrescued dropped hadiths with rare phrases do NOT appear in hadiths_fts
            unrescued = conn.execute(
                """
                SELECT matn_clean FROM dropped_hadiths
                WHERE rescued_into_hadith_id IS NULL AND length(matn_clean) > 60
                LIMIT 200
                """
            ).fetchall()
            checked_unique = 0
            for u in unrescued:
                toks = [t for t in u["matn_clean"].split() if len(t) >= 5][:4]
                if len(toks) < 4:
                    continue
                phrase_q = " ".join(toks)
                in_hadiths = conn.execute(
                    "SELECT COUNT(*) FROM hadiths WHERE matn_clean LIKE ?",
                    (f"%{' '.join(toks[:3])}%",),
                ).fetchone()[0]
                if in_hadiths == 0:
                    fts_hits = conn.execute(
                        "SELECT COUNT(*) FROM hadiths_fts WHERE hadiths_fts MATCH ?",
                        (f'"{phrase_q}"',),
                    ).fetchone()[0]
                    self.assertEqual(fts_hits, 0, f"Quarantined text leaked into hadiths_fts: {phrase_q}")
                    checked_unique += 1
                    if checked_unique >= 5:
                        break
            self.assertGreaterEqual(checked_unique, 5)
        finally:
            conn.close()

    def test_gate3_scholarly_rules_mukhtalaf_maqtu_sahihayn_and_marfu_mawquf(self) -> None:
        conn = _open_ro()
        try:
            # 1. ALL mukhtalaf rows have authenticator + 1..3 weakeners
            mukh_rows = conn.execute(
                """
                SELECT id, book_id, hadith_num, grade_authenticated_by, grade_weakened_by
                FROM hadiths WHERE grade_tier = 'mukhtalaf'
                """
            ).fetchall()
            self.assertGreaterEqual(len(mukh_rows), 3000)
            for r in mukh_rows:
                self.assertTrue(r["grade_authenticated_by"].strip(), f"Empty auth on mukhtalaf id={r['id']}")
                parts = [p.strip() for p in r["grade_weakened_by"].split("؛") if p.strip()]
                self.assertTrue(
                    1 <= len(parts) <= 3,
                    f"Invalid weakeners count ({len(parts)}) on mukhtalaf id={r['id']}: {r['grade_weakened_by']}",
                )

            # 2. Maqtu preservation & default search isolation vs --include-maqtu
            maqtu_cnt = conn.execute(
                "SELECT COUNT(*) FROM hadiths WHERE narration_type = 'maqtu'"
            ).fetchone()[0]
            self.assertGreaterEqual(maqtu_cnt, 2000)

            default_search = conn.execute(
                """
                SELECT h.narration_type FROM hadiths_fts f
                JOIN hadiths h ON h.id = f.rowid
                WHERE hadiths_fts MATCH 'الصلاه'
                  AND h.narration_type IN ('marfu', 'qudsi', 'muallaq')
                LIMIT 50
                """
            ).fetchall()
            self.assertGreater(len(default_search), 0)
            self.assertTrue(all(r["narration_type"] != "maqtu" for r in default_search))

            include_maqtu = conn.execute(
                """
                SELECT h.id FROM hadiths_fts f
                JOIN hadiths h ON h.id = f.rowid
                WHERE hadiths_fts MATCH 'الصلاه'
                  AND h.narration_type = 'maqtu'
                LIMIT 10
                """
            ).fetchall()
            self.assertGreater(len(include_maqtu), 0)

            # 3. Decision #3 — Sahihayn Immunity: ZERO connected marfu/qudsi in Bukhari/Muslim != sahih!
            sahihayn_viol = conn.execute(
                """
                SELECT COUNT(*) FROM hadiths
                WHERE book_id IN (1681, 1727)
                  AND narration_type IN ('marfu', 'qudsi')
                  AND grade_tier != 'sahih'
                """
            ).fetchone()[0]
            self.assertEqual(sahihayn_viol, 0)

            # 4. Decision #4 — Marfu vs Mawquf kept separate & linked via identical cluster_id
            b939 = conn.execute(
                "SELECT id, narration_type, cluster_id FROM hadiths WHERE book_id = 1681 AND hadith_num = '939'"
            ).fetchone()
            im1099 = conn.execute(
                "SELECT id, narration_type, cluster_id FROM hadiths WHERE book_id = 98138 AND hadith_num = '1099'"
            ).fetchone()
            self.assertIsNotNone(b939)
            self.assertIsNotNone(im1099)
            self.assertEqual(b939["narration_type"], "marfu")
            self.assertEqual(im1099["narration_type"], "mawquf")
            self.assertNotEqual(b939["id"], im1099["id"])
            self.assertIsNotNone(b939["cluster_id"])
            self.assertEqual(b939["cluster_id"], im1099["cluster_id"])

            mm_clusters = conn.execute(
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
            self.assertGreaterEqual(mm_clusters, 500)
        finally:
            conn.close()

    def test_gate4_golden_dedupe_ziyadat_tier3_and_majma_rescue(self) -> None:
        conn = _open_ro()
        try:
            # 1. Golden Case 1 — Tasbih after prayer (Muslim #597 'تمام المائة' preserved & duplicates folded)
            tasbih_hits = conn.execute(
                """
                SELECT h.book_id, h.hadith_num, h.matn_original, h.takhrij_other_sources
                FROM hadiths_fts f
                JOIN hadiths h ON h.id = f.rowid
                JOIN books b ON b.book_id = h.book_id
                WHERE hadiths_fts MATCH 'ثلاثا وثلاثين دبر'
                ORDER BY b.tier ASC, bm25(hadiths_fts) ASC
                LIMIT 15
                """
            ).fetchall()
            combined_tasbih = " ".join(r["matn_original"] for r in tasbih_hits)
            self.assertIn("تَمَامَ الْمِائَةِ", combined_tasbih)

            m597 = conn.execute(
                "SELECT takhrij_other_sources FROM hadiths WHERE book_id = 1727 AND hadith_num = '597'"
            ).fetchone()
            self.assertIsNotNone(m597)
            m597_takh = {(c["book_id"], str(c["hadith_num"])) for c in json.loads(m597["takhrij_other_sources"])}
            self.assertIn((25794, "8834"), m597_takh)
            self.assertIn((61, "16915"), m597_takh)
            self.assertIn((1446, "750"), m597_takh)

            # 2. Golden Case 2 — Camel meat & praying in camel pens (Muslim #360 & Abu Dawud #184 deduplicated)
            camel_hits = conn.execute(
                """
                SELECT h.book_id, h.hadith_num, h.cluster_id, h.matn_original, h.takhrij_other_sources
                FROM hadiths_fts f
                JOIN hadiths h ON h.id = f.rowid
                WHERE hadiths_fts MATCH '"لحوم الابل"'
                  AND h.narration_type IN ('marfu','qudsi','muallaq')
                """
            ).fetchall()
            self.assertGreater(len(camel_hits), 0)
            # Across all 14 books & 6 distinct Companions, total rows stay compact and NO single wording cluster repeats 15x!
            self.assertLessEqual(len(camel_hits), 25, f"Too many camel-meat rows across 14 books: {len(camel_hits)}")
            from collections import Counter
            cl_counts = Counter(r["cluster_id"] for r in camel_hits if r["cluster_id"])
            self.assertLess(max(cl_counts.values(), default=0), 6, f"Single camel-meat wording duplicated: {cl_counts}")
            self.assertTrue(any("مَبارِكِ الإبل" in r["matn_original"] or "مبارك الإبل" in r["matn_original"] for r in camel_hits))

            ad184 = conn.execute(
                "SELECT takhrij_other_sources FROM hadiths WHERE book_id = 117359 AND hadith_num = '184'"
            ).fetchone()
            self.assertIsNotNone(ad184)
            ad184_takh = {(c["book_id"], str(c["hadith_num"])) for c in json.loads(ad184["takhrij_other_sources"])}
            self.assertIn((98138, "494"), ad184_takh)
            self.assertIn((117359, "493"), ad184_takh)

            # 3. Golden Case 3 — Tier-3 (Mustadrak 1200 & Ibn Khuzaymah 1446) matches folded into Tier-1
            for t3_bid, t3_num, t1_bid, t1_num in (
                (1200, "1120", 1681, "963"),
                (1200, "7367", 1727, "1054"),
                (1446, "2259", 1681, "57"),
                (1446, "683", 1681, "820"),
            ):
                t3_top = conn.execute(
                    "SELECT id FROM hadiths WHERE book_id = ? AND hadith_num = ?",
                    (t3_bid, t3_num),
                ).fetchone()
                self.assertIsNone(t3_top, f"Tier-3 duplicate {t3_bid}#{t3_num} should be folded into {t1_bid}#{t1_num}")
                t1_row = conn.execute(
                    "SELECT takhrij_other_sources FROM hadiths WHERE book_id = ? AND hadith_num = ?",
                    (t1_bid, t1_num),
                ).fetchone()
                self.assertIsNotNone(t1_row)
                t1_takh = {(c["book_id"], str(c["hadith_num"])) for c in json.loads(t1_row["takhrij_other_sources"])}
                self.assertIn((t3_bid, t3_num), t1_takh)

            # 4. Golden Case 4 — Decision #5 Majma' is_ahmad_only rescued as mukhtalaf & linked from dropped_hadiths
            for m_num, a_drop_num in (("226", "11050"), ("163", "14763"), ("166", "16194")):
                m_row = conn.execute(
                    """
                    SELECT id, grade_tier, grade_authenticated_by, grade_weakened_by
                    FROM hadiths WHERE book_id = 61 AND hadith_num = ?
                    """,
                    (m_num,),
                ).fetchone()
                self.assertIsNotNone(m_row, f"Rescued Majma #{m_num} missing from hadiths")
                self.assertEqual(m_row["grade_tier"], "mukhtalaf")
                self.assertIn("مجمع الزوائد", m_row["grade_authenticated_by"])
                self.assertIn("الأرنؤوط", m_row["grade_weakened_by"])

                d_row = conn.execute(
                    "SELECT rescued_into_hadith_id FROM dropped_hadiths WHERE book_id = 25794 AND hadith_num = ?",
                    (a_drop_num,),
                ).fetchone()
                self.assertIsNotNone(d_row)
                self.assertEqual(d_row["rescued_into_hadith_id"], m_row["id"])
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
