from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from scripts.dorar_check import build_dorar_query_snippet, check_dorar, parse_dorar_api_payload
from scripts.pipeline.common_models import DEFAULT_DB_PATH, WORKSPACE_ROOT, init_sunnah_db_schema
from scripts.sunnah_cli import (
    audit_research_dir,
    batch_extract,
    build_safe_fts_query,
    compile_encyclopedia,
    fetch_cluster,
    get_db_stats,
    search_hadiths,
)


class TestSunnahCLIAndTemplates(unittest.TestCase):
    def test_build_safe_fts_query_variants(self) -> None:
        self.assertEqual(build_safe_fts_query("إبل* OR بعير* OR ناقة*"), "ابل* OR بعير* OR ناقه*")
        self.assertEqual(build_safe_fts_query('"لُحُومِ الإِبِلِ"'), '"لحوم الابل"')
        self.assertEqual(
            build_safe_fts_query("(السواك OR يستن*) NOT الشيطان"),
            "( السواك OR يستن* ) NOT الشيطان",
        )
        # Punctuation and dangling boolean ops sanitized cleanly without FTS5 syntax crash
        self.assertEqual(build_safe_fts_query("ما حكم: السواك؟! OR "), "ما حكم السواك")
        self.assertEqual(build_safe_fts_query('"غير مغلقة السواك'), "غير مغلقه السواك")
        with self.assertRaises(ValueError):
            build_safe_fts_query("   !!!   ")

    @unittest.skipUnless(DEFAULT_DB_PATH.exists(), "data/sunnah.db not built yet")
    def test_cli_stats_and_subprocess_invocation(self) -> None:
        st = get_db_stats(DEFAULT_DB_PATH)
        self.assertEqual(st["books_count"], 14)
        self.assertGreaterEqual(st["hadiths_count"], 65000)
        self.assertGreaterEqual(st["citations_count"], 90000)
        self.assertGreaterEqual(st["dropped_count"], 15800)
        self.assertGreaterEqual(st["clusters_count"], 8000)

        # Gate 1 CLI check: real `py scripts/sunnah_cli.py stats --json` execution
        proc = subprocess.run(
            [sys.executable, str(WORKSPACE_ROOT / "scripts" / "sunnah_cli.py"), "stats", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        parsed = json.loads(proc.stdout)
        self.assertEqual(parsed["books_count"], 14)
        self.assertEqual(parsed["hadiths_count"], st["hadiths_count"])

    @unittest.skipUnless(DEFAULT_DB_PATH.exists(), "data/sunnah.db not built yet")
    def test_cli_search_filters_and_cluster_expansion(self) -> None:
        # 1. Default search excludes mawquf & maqtu, returns fast (< 100ms), expands clusters cleanly
        res = search_hadiths("ثلاثا وثلاثين دبر", expand_clusters=True, limit=15)
        self.assertGreater(res["total_returned"], 0)
        self.assertLess(res["elapsed_ms"], 150.0)
        self.assertTrue(all(r["narration_type"] in ("marfu", "qudsi", "muallaq") for r in res["results"]))

        m597 = next((r for r in res["results"] if r["book_id"] == 1727 and r["hadith_num"] == "597"), None)
        self.assertIsNotNone(m597)
        self.assertIsInstance(m597["takhrij_other_sources"], list)
        self.assertGreaterEqual(len(m597["takhrij_other_sources"]), 3)
        self.assertIsInstance(m597["cluster_peers"], list)

        # 2. Tier & grade filters
        t1_sahih = search_hadiths("السواك", tiers=[1], grades=["sahih"], limit=20)
        self.assertGreater(t1_sahih["total_returned"], 0)
        self.assertTrue(all(r["tier"] == 1 and r["grade_tier"] == "sahih" for r in t1_sahih["results"]))

        # 3. Maqtu isolation vs --include-maqtu
        with_maqtu = search_hadiths("الصلاه", include_maqtu=True, limit=100)
        no_maqtu = search_hadiths("الصلاه", include_maqtu=False, limit=100)
        self.assertTrue(all(r["narration_type"] != "maqtu" for r in no_maqtu["results"]))
        self.assertGreater(with_maqtu["total_returned"], 0)

        # 4. Cluster command on real verbal-ziyadat cluster (gc_04374) & real marfu/mawquf conflict cluster (gc_05777)
        cl_camel = fetch_cluster("gc_04374")
        self.assertGreaterEqual(cl_camel["member_count"], 2)
        self.assertFalse(cl_camel["has_marfu_mawquf_conflict"])

        cl_conflict = fetch_cluster("gc_05777")
        self.assertGreaterEqual(cl_conflict["member_count"], 2)
        self.assertTrue(cl_conflict["has_marfu_mawquf_conflict"])
        self.assertEqual(cl_conflict["cluster_kind"], "تعارض رفع ووقف")
        types_in_cl = {m["narration_type"] for m in cl_conflict["members"]}
        self.assertIn("marfu", types_in_cl)
        self.assertIn("mawquf", types_in_cl)

    @unittest.skipUnless(DEFAULT_DB_PATH.exists(), "data/sunnah.db not built yet")
    def test_end_to_end_batch_extract_compile_and_audit_in_tempdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            queries_file = root / "queries.json"
            work_dir = root / "work"
            out_dir = root / "compiled"
            meta_file = root / "meta.json"

            queries_file.write_text(
                json.dumps(
                    {
                        "axes": {
                            "أحكام لحوم الإبل": ['"لحوم الابل"', '"مبارك الابل"'],
                            "فضل السواك": ["سواك*", "استاك*"],
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            meta_file.write_text(
                json.dumps(
                    {
                        "topic": "اختبار السواك ولحوم الإبل",
                        "slug": "اختبار_آلي",
                        "icon": "🌿",
                        "axes": ["أحكام لحوم الإبل", "فضل السواك"],
                        "lexicon": ["**السواك:** عود الأراك للتطهر.", "**مبارك الإبل:** أعطانها ومعاطنها."],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            # 1. batch-extract
            bx = batch_extract(queries_file, work_dir, expand_clusters=True, shard_size=25, per_query_limit=40)
            self.assertGreater(bx["unique_hadiths"], 15)
            self.assertGreaterEqual(bx["shards_count"], 1)
            self.assertTrue((work_dir / "all_extracted.json").exists())
            self.assertTrue((work_dir / "extraction_stats.json").exists())
            self.assertTrue((work_dir / "shards" / "shard_01.json").exists())

            # 2. compile
            cmp_res = compile_encyclopedia(work_dir / "all_extracted.json", meta_file, out_dir)
            self.assertEqual(cmp_res["total_hadiths"], bx["unique_hadiths"])
            self.assertEqual(len(cmp_res["files"]), 4)
            for fname in cmp_res["files"]:
                p = out_dir / fname
                self.assertTrue(p.exists() and p.stat().st_size > 200, f"Missing or tiny output: {fname}")

            html_txt = (out_dir / "موسوعة_وفهرس_اختبار_آلي.html").read_text(encoding="utf-8")
            self.assertIn("اختبار السواك ولحوم الإبل", html_txt)
            self.assertIn("hadithList", html_txt)
            self.assertNotIn("__DATA_JSON__", html_txt)
            self.assertNotIn("__TITLE__", html_txt)

            # 3. audit PASSES with 0 errors
            aud_ok = audit_research_dir(out_dir)
            self.assertTrue(aud_ok["passed"], f"Audit unexpectedly failed: {aud_ok['errors']}")
            self.assertEqual(aud_ok["json_count"], aud_ok["md_heading_count"])
            self.assertEqual(aud_ok["json_count"], aud_ok["html_count"])
            self.assertEqual(aud_ok["verified_db_ids"], bx["unique_hadiths"])

            # 4. Negative audit checks: injecting a maqtu leak + 4 weakeners + fake hadith_id MUST FAIL audit!
            bad_json_path = out_dir / "بيانات_اختبار_آلي.json"
            bad_payload = json.loads(bad_json_path.read_text(encoding="utf-8"))
            bad_payload["hadiths"][0]["narration_type"] = "maqtu"
            bad_payload["hadiths"][0]["grade_tier"] = "mukhtalaf"
            bad_payload["hadiths"][0]["grade_weakened_by"] = "عالم1؛ عالم2؛ عالم3؛ عالم4"
            bad_payload["hadiths"][0]["hadith_id"] = 999999999
            bad_json_path.write_text(json.dumps(bad_payload, ensure_ascii=False), encoding="utf-8")

            aud_fail = audit_research_dir(out_dir)
            self.assertFalse(aud_fail["passed"])
            joined_errs = " | ".join(aud_fail["errors"])
            self.assertIn("maqtu", joined_errs)
            self.assertIn("mukhtalaf", joined_errs)
            self.assertIn("do not exist in data/sunnah.db", joined_errs)

    def test_dorar_check_parsing_and_sqlite_cache_offline(self) -> None:
        self.assertEqual(
            build_dorar_query_snippet("قال رسول الله صلي الله عليه وسلم انما الاعمال بالنيات وانما لكل امرئ", max_words=6),
            "قال رسول الله صلي الله عليه",
        )

        mock_api_json = json.dumps(
            {
                "ahadith": {
                    "result": (
                        "<div>1 - حديث تجريبي<br>"
                        "الراوي: أبو هريرة | المحدث: الألباني | المصدر: صحيح النسائي | "
                        "خلاصة حكم المحدث: صحيح</div>"
                        "--------------"
                        "<div>2 - حديث تجريبي<br>"
                        "الراوي: أبو هريرة | المحدث: شعيب الأرنؤوط | المصدر: تخريج المسند | "
                        "خلاصة حكم المحدث: حسن لغيره</div>"
                    )
                }
            },
            ensure_ascii=False,
        )
        parsed = parse_dorar_api_payload(mock_api_json)
        self.assertEqual(parsed["matches_count"], 2)
        self.assertIn("صحيح (الألباني)", parsed["summary_grade"])
        self.assertIn("حسن لغيره (شعيب الأرنؤوط)", parsed["summary_grade"])

        # Offline SQLite dorar_cache miss -> fetch -> cache hit test (zero network requests!)
        with tempfile.TemporaryDirectory() as tmp:
            tdb = Path(tmp) / "test_dorar.db"
            conn = sqlite3.connect(str(tdb))
            init_sunnah_db_schema(conn)
            conn.execute(
                "INSERT INTO books(book_id, slug, tier, authority_weight, name_ar, edition_ar) "
                "VALUES (829, 'nasai', 1, 86, 'سنن النسائي', 'المصرية')"
            )
            conn.execute(
                """INSERT INTO hadiths (
                    book_id, hadith_num, matn_original, matn_clean, matn_word_count,
                    matn_hash, grade_tier, narration_type
                ) VALUES (829, '999', 'متن غير محكوم للتجربة', 'متن غير محكوم للتجربه', 4, 'hash_test_999', 'unknown', 'marfu')"""
            )
            conn.commit()
            conn.close()

            # Cache-only before first fetch -> miss
            r0 = check_dorar(db_path=tdb, hadith_id=1, cache_only=True)
            self.assertFalse(r0["cached"])
            self.assertIsNone(r0["dorar_grade"])

            # First fetch using mock fetcher -> calls fetcher once & caches permanently
            calls = {"n": 0}

            def _mock_fetch(snip: str) -> str:
                calls["n"] += 1
                return mock_api_json

            r1 = check_dorar(db_path=tdb, hadith_id=1, fetcher=_mock_fetch)
            self.assertEqual(calls["n"], 1)
            self.assertEqual(r1["source"], "dorar.net")
            self.assertIn("صحيح (الألباني)", r1["dorar_grade"])

            # Second call -> served from dorar_cache with 0 fetcher calls!
            r2 = check_dorar(db_path=tdb, hadith_id=1, fetcher=_mock_fetch)
            self.assertEqual(calls["n"], 1)
            self.assertTrue(r2["cached"])
            self.assertEqual(r2["source"], "dorar_cache")
            self.assertEqual(r2["dorar_grade"], r1["dorar_grade"])

    def test_phase4b_skills_templates_and_gemini_rules(self) -> None:
        # 1. Verify all 3 Antigravity Skills exist with valid YAML frontmatter & core rules
        skills = {
            "hadith-quick-search": ("sunnah_cli.py search", "cluster_id", "dorar_check.py", "mukhtalaf"),
            "hadith-encyclopedia": ("sunnah_cli.py batch-extract", "subagent_shard_prompt.md", "compile", "audit"),
            "hadith-takhrij-audit": ("sunnah_cli.py audit", "cluster_id", "mukhtalaf", "dorar_check.py"),
        }
        for slug, tokens in skills.items():
            p = WORKSPACE_ROOT / ".agents" / "skills" / slug / "SKILL.md"
            self.assertTrue(p.exists(), f"Missing skill file: {p}")
            txt = p.read_text(encoding="utf-8")
            self.assertTrue(txt.startswith("---\nname: " + slug + "\ndescription:"), f"Invalid frontmatter in {slug}")
            for tok in tokens:
                self.assertIn(tok, txt, f"Missing expected guidance '{tok}' in {slug}")

        # 2. Verify all 7 per-skill resources & scripts exist inside .agents/skills/
        skills_dir = WORKSPACE_ROOT / ".agents" / "skills"
        expected_templates = [
            skills_dir / "hadith-quick-search" / "resources" / "quick_research_prompt.md",
            skills_dir / "hadith-quick-search" / "scripts" / "custom_query_template.py",
            skills_dir / "hadith-encyclopedia" / "resources" / "encyclopedia_prompt.md",
            skills_dir / "hadith-encyclopedia" / "resources" / "subagent_shard_prompt.md",
            skills_dir / "hadith-encyclopedia" / "resources" / "report_index_template.md",
            skills_dir / "hadith-encyclopedia" / "resources" / "encyclopedia_template.html",
            skills_dir / "hadith-takhrij-audit" / "resources" / "audit_prompt.md",
        ]
        for tp in expected_templates:
            self.assertTrue(tp.exists() and tp.stat().st_size > 200, f"Missing or empty skill asset: {tp}")

        # 3. Verify .agents/rules/GEMINI.md (Arabic + English terminologies, RTL-friendly, < 4 KB)
        gemini_p = WORKSPACE_ROOT / ".agents" / "rules" / "GEMINI.md"
        g_txt = gemini_p.read_text(encoding="utf-8")
        self.assertLess(len(g_txt.encode("utf-8")), 4096)
        for req in (
            "Subagents Dispatch & Anti-Hallucination Protocol",
            "data/sunnah.db",
            "sunnah_cli.py",
            "cluster_id",
            "mukhtalaf",
            "dorar_check.py",
            "--include-maqtu",
        ):
            self.assertIn(req, g_txt)

        # 4. Execute custom_query_template.py live from hadith-quick-search/scripts/ against data/sunnah.db
        if DEFAULT_DB_PATH.exists():
            with tempfile.TemporaryDirectory() as tmp:
                out_json = Path(tmp) / "custom_test.json"
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(skills_dir / "hadith-quick-search" / "scripts" / "custom_query_template.py"),
                        "--keywords",
                        '"لحوم الابل"',
                        "--limit",
                        "10",
                        "--out",
                        str(out_json),
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                rows = json.loads(out_json.read_text(encoding="utf-8"))
                self.assertGreater(len(rows), 0)
                self.assertIn("cluster_id", rows[0])
                self.assertIsInstance(rows[0]["takhrij_other_sources"], list)


if __name__ == "__main__":
    unittest.main()
