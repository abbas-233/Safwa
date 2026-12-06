from __future__ import annotations

import sqlite3
import unittest

from scripts.pipeline.base_parser import HeadingTracker, parse_arabic_int, split_page_footnote
from scripts.pipeline.book_gate_runner import evaluate_book_gates
from scripts.pipeline.common_arabic import (
    classify_grade_text,
    clean_raw_markup,
    compute_matn_hash,
    extract_sahabi_and_matn,
    format_mukhtalaf_weakeners,
    normalize_ar,
)
from scripts.pipeline.common_models import RawExtractedItem, load_manifest
from scripts.pipeline.local_dedupe import deduplicate_within_book


def _sample_item(
    *,
    num: str,
    matn: str,
    sahabi: str = "أبو هريرة",
    grade: str = "sahih",
    ntype: str = "marfu",
    book_id: int = 1681,
) -> RawExtractedItem:
    mc = normalize_ar(matn)
    return RawExtractedItem(
        book_id=book_id,
        book_name="صحيح البخاري",
        tier=1,
        authority_weight=100,
        hadith_num=num,
        hadith_num_int=parse_arabic_int(num),
        vol="1",
        page_num=10,
        chapter_ar="كتاب الإيمان > باب",
        sahabi_name=sahabi,
        matn_original=matn,
        matn_clean=mc,
        matn_word_count=len(mc.split()),
        matn_hash=compute_matn_hash(mc),
        grade_tier=grade,  # type: ignore[arg-type]
        narration_type=ntype,  # type: ignore[arg-type]
    )


class TestPhase0Foundation(unittest.TestCase):
    def test_sqlite_fts5_available(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE VIRTUAL TABLE t USING fts5(matn_clean)")
        conn.execute(
            "INSERT INTO t(matn_clean) VALUES (?)",
            (normalize_ar("إِنَّمَا الأَعْمَالُ بِالنِّيَّاتِ"),),
        )
        rows = conn.execute(
            "SELECT rowid FROM t WHERE t MATCH ?", (normalize_ar("انما الاعمال"),)
        ).fetchall()
        self.assertEqual(len(rows), 1)
        conn.close()

    def test_manifest_has_14_locked_books(self) -> None:
        manifest = load_manifest()
        books = manifest["books"]
        self.assertEqual(len(books), 14)
        expected_ids = [
            1681, 1727, 117359, 1363, 829, 98138, 1699,
            25794, 21795, 61, 22804, 14440, 1200, 1446,
        ]
        self.assertEqual([b["turath_id"] for b in books], expected_ids)

    def test_normalize_arabic_variants(self) -> None:
        v1 = normalize_ar("إِنَّمَا الأَعْمَالُ بِالنِّيَّاتِ")
        v2 = normalize_ar("إنما الاعمال بالنيات")
        v3 = normalize_ar("إِنَّـمَا الآعْمَالُ بِالنِّيَّاتِ!")
        self.assertEqual(v1, v2)
        self.assertEqual(v2, v3)
        self.assertEqual(compute_matn_hash(v1), compute_matn_hash(v3))

    def test_ligatures_entities_and_page_markers_cleaning(self) -> None:
        raw = '&quot;كَانَ رَسُولُ اللَّهِ ﷺ ⦗٦٨٧⦘ يَغْسِلُ مَا أَصَابَهُ&quot; ﵁'
        cleaned = clean_raw_markup(raw, preserve_newlines=False)
        self.assertNotIn("&quot;", cleaned)
        self.assertNotIn("⦗٦٨٧⦘", cleaned)
        self.assertIn('"', cleaned)
        # Hash ignores ﷺ / ﵁ / ﷾ differences
        h1 = compute_matn_hash("قال رسول الله ﷺ: إنما الأعمال بالنيات ﵁ والله ﷾ أعلم")
        h2 = compute_matn_hash(
            "قال رسول الله صلى الله عليه وسلم إنما الأعمال بالنيات رضي الله عنه والله سبحانه وتعالى أعلم"
        )
        self.assertEqual(h1, h2)

    def test_extract_sahabi_and_strip_isnad(self) -> None:
        bukhari_1 = (
            "حَدَّثَنَا الْحُمَيْدِيُّ عَبْدُ اللَّهِ بْنُ الزُّبَيْرِ، قَالَ: حَدَّثَنَا سُفْيَانُ، "
            "عَنْ عُمَرَ بْنِ الْخَطَّابِ رَضِيَ اللَّهُ عَنْهُ قَالَ: سَمِعْتُ رَسُولَ اللَّهِ ﷺ يَقُولُ: "
            "«إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ، وَإِنَّمَا لِكُلِّ امْرِئٍ مَا نَوَى»"
        )
        sahabi, matn = extract_sahabi_and_matn(bukhari_1)
        self.assertIn("عُمَرَ", sahabi)
        self.assertNotIn("الْحُمَيْدِيُّ", matn)
        self.assertNotIn("سُفْيَانُ", matn)
        self.assertIn("إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ", matn)

    def test_extract_sahabi_with_unicode_taraddi_ligature(self) -> None:
        text = (
            "حَدَّثَنَا عُثْمَانُ بْنُ أَبِي شَيْبَةَ، حَدَّثَنَا طَلْحَةُ بْنُ يَحْيَى، "
            "عَنِ ابْنِ عُمَرَ ﵄: «أَنَّهُ كَانَ يَرْمِي الْجَمْرَةَ الدُّنْيَا بِسَبْعِ حَصَيَاتٍ»"
        )
        sahabi, matn = extract_sahabi_and_matn(text)
        self.assertIn("ابْنِ عُمَرَ", sahabi)
        self.assertNotIn("عُثْمَانُ", matn)
        self.assertIn("يَرْمِي الْجَمْرَةَ", matn)

    def test_extract_sahabi_via_html_tags_bukhari_style(self) -> None:
        raw_html = (
            'حَدَّثَنَا <a href="inr://man-4316">عُثْمَانُ بْنُ أَبِي شَيْبَةَ </a>: '
            'حَدَّثَنَا <a href="inr://man-7248">يُونُسُ، </a>'
            'عَنِ <a href="inr://man-3807">ابْنِ عُمَرَ </a>﵄: '
            '<hadeeth-851>«أَنَّهُ كَانَ يَرْمِي الْجَمْرَةَ الدُّنْيَا بِسَبْعِ حَصَيَاتٍ»'
        )
        sahabi, matn = extract_sahabi_and_matn(clean_raw_markup(raw_html), raw_html=raw_html)
        self.assertEqual(sahabi, "ابْنِ عُمَرَ")
        self.assertNotIn("<a", matn)
        self.assertNotIn("<hadeeth", matn)
        self.assertNotIn("عُثْمَانُ", matn)
        self.assertIn("يَرْمِي الْجَمْرَةَ", matn)

    def test_extract_sahabi_with_tahwil_multiple_chains(self) -> None:
        text = (
            "حَدَّثَنَا يَحْيَى بْنُ يَحْيَى عَنْ مَالِكٍ عَنْ نَافِعٍ عَنِ ابْنِ عُمَرَ، "
            "ح وَحَدَّثَنَا قُتَيْبَةُ بْنُ سَعِيدٍ حَدَّثَنَا لَيْثٌ عَنْ سَعِيدٍ "
            "عَنْ أَبِي هُرَيْرَةَ ﵁ أَنَّ رَسُولَ اللَّهِ ﷺ قَالَ: «لَا يَصُومُ أَحَدُكُمْ يَوْمَ الْجُمُعَةِ إِلَّا يَوْمًا قَبْلَهُ أَوْ بَعْدَهُ»"
        )
        sahabi, matn = extract_sahabi_and_matn(text)
        self.assertIn("أَبِي هُرَيْرَةَ", sahabi)
        self.assertNotIn("قُتَيْبَةُ", matn)
        self.assertNotIn("يَحْيَى", matn)
        self.assertIn("يَوْمَ الْجُمُعَةِ", matn)

        # Parenthesized Tahwil '(ح)' (Nasa'i 829 style) and uncomma'd 'عن <صحابي> أن رسول الله ﷺ'
        nasai_tahwil = (
            "أَخْبَرَنَا قُتَيْبَةُ عَنْ مَالِكٍ عَنْ نَافِعٍ عَنِ ابْنِ عُمَرَ "
            "(ح) وَأَخْبَرَنَا إِسْحَاقُ حَدَّثَنَا وَكِيعٌ عَنْ أَبِي قَيْسٍ عَنْ هُذَيْلِ بْنِ شُرَحْبِيلَ "
            "عَنْ الْمُغِيرَةِ بْنِ شُعْبَةَ أَنَّ رَسُولَ اللَّهِ ﷺ «مَسَحَ عَلَى الْجَوْرَبَيْنِ وَالنَّعْلَيْنِ»"
        )
        sah2, matn2 = extract_sahabi_and_matn(nasai_tahwil)
        self.assertEqual(sah2, "الْمُغِيرَةِ بْنِ شُعْبَةَ")
        self.assertNotIn("قُتَيْبَةُ", matn2)
        self.assertNotIn("هُذَيْلِ", matn2)
        self.assertIn("الْجَوْرَبَيْنِ", matn2)

    def test_extract_failsafe_on_short_no_isnad_text(self) -> None:
        short_hadith = "عَنْ أَبِي هُرَيْرَةَ قَالَ: قَالَ رَسُولُ اللَّهِ ﷺ: «الْكَلِمَةُ الطَّيِّبَةُ صَدَقَةٌ»"
        sahabi, matn = extract_sahabi_and_matn(short_hadith)
        self.assertIn("أَبِي هُرَيْرَةَ", sahabi)
        self.assertIn("الْكَلِمَةُ الطَّيِّبَةُ صَدَقَةٌ", matn)

    def test_format_mukhtalaf_weakeners_max_3(self) -> None:
        weakeners = ["الذهبي", "الأرنؤوط", "الألباني", "أبو حاتم", "ابن الجوزي", "الذهبي"]
        formatted = format_mukhtalaf_weakeners(weakeners, max_items=3)
        self.assertEqual(formatted, "الذهبي؛ الأرنؤوط؛ الألباني")

    def test_conservative_classify_grade_text(self) -> None:
        # Pure weak -> daif_consensus
        g, reason = classify_grade_text("إسناده ضعيف لضعف فلان وانقطاعه")
        self.assertEqual(g, "daif_consensus")
        self.assertTrue(bool(reason))

        # Weak chain but authenticated by shawahid -> sahih (NEVER dropped)
        g, reason = classify_grade_text("إسناده ضعيف لضعف مجالد، والحديث صحيح بشواهده")
        self.assertEqual(g, "sahih")
        self.assertEqual(reason, "")

        # Disputed (Hakim authenticates, Dhahabi weakens) -> mukhtalaf (NEVER dropped)
        g, reason = classify_grade_text("هذا حديث صحيح الإسناد، وتعقبه الذهبي: إسناده ضعيف")
        self.assertEqual(g, "mukhtalaf")
        self.assertEqual(reason, "")

        # Pure sahih & hasan
        self.assertEqual(classify_grade_text("إسناده صحيح على شرط الشيخين")[0], "sahih")
        self.assertEqual(classify_grade_text("إسناده حسن")[0], "hasan")


class TestStep0PerBookInfrastructure(unittest.TestCase):
    def test_heading_tracker_hierarchy_and_page_lookup(self) -> None:
        tracker = HeadingTracker(
            [
                {"title": "كتاب الإيمان", "level": 1, "page": 17},
                {"title": "باب حلاوة الإيمان", "level": 2, "page": 33},
                {"title": "فرع دقيق", "level": 3, "page": 35},
                {"title": "باب علامة الإيمان", "level": 2, "page": 40},
                {"title": "كتاب العلم", "level": 1, "page": 110},
            ]
        )
        self.assertEqual(tracker.path_for_page(10), "")
        self.assertEqual(tracker.path_for_page(20), "كتاب الإيمان")
        self.assertEqual(tracker.path_for_page(34), "كتاب الإيمان > باب حلاوة الإيمان")
        self.assertEqual(tracker.path_for_page(36), "كتاب الإيمان > باب حلاوة الإيمان > فرع دقيق")
        self.assertEqual(tracker.path_for_page(45), "كتاب الإيمان > باب علامة الإيمان")
        self.assertEqual(tracker.path_for_page(115), "كتاب العلم")

    def test_split_page_footnote_and_dots_continuation(self) -> None:
        body, fn = split_page_footnote("متن الحديث الأول\n_________\n(١) إسناده صحيح.")
        self.assertEqual(body, "متن الحديث الأول")
        self.assertIn("إسناده صحيح", fn)

        body2, fn2 = split_page_footnote(". . . . . . . . .\n_________\n= تتمة الحاشية السابقة")
        self.assertEqual(body2, "")
        self.assertIn("تتمة الحاشية", fn2)

    def test_raw_extracted_item_jsonl_roundtrip(self) -> None:
        item = _sample_item(num="١٧٥١", matn="إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ")
        item.internal_takhrij = [{"vol": "1", "page_num": 54, "hadith_num": "٥٤"}]
        item.local_cluster_id = "bukhari_c00001"
        restored = RawExtractedItem.from_dict(item.to_dict())
        self.assertEqual(restored, item)
        self.assertEqual(restored.hadith_num_int, 1751)

    def test_local_dedupe_strict_merge_vs_subset_cluster_preservation(self) -> None:
        # Pair A: exact/near-exact duplicate -> MUST merge into 1 with internal_takhrij
        a1 = _sample_item(
            num="1",
            matn="إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ وَإِنَّمَا لِكُلِّ امْرِئٍ مَا نَوَى فَمَنْ كَانَتْ هِجْرَتُهُ إِلَى اللَّهِ وَرَسُولِهِ فَهِجْرَتُهُ إِلَى اللَّهِ وَرَسُولِهِ",
        )
        a2 = _sample_item(
            num="54",
            matn="إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ وَإِنَّمَا لِكُلِّ امْرِئٍ مَا نَوَى فَمَنْ كَانَتْ هِجْرَتُهُ إِلَى اللَّهِ وَرَسُولِهِ فَهِجْرَتُهُ إِلَى اللَّهِ وَرَسُولِهِ",
        )
        # Pair B: short vs long with genuine Ziyadah (Tasbih) -> MUST NOT delete; link by local_cluster_id!
        b_short = _sample_item(
            num="843",
            matn="تُسَبِّحُونَ وَتَحْمَدُونَ وَتُكَبِّرُونَ خَلْفَ كُلِّ صَلَاةٍ ثَلَاثًا وَثَلَاثِينَ",
        )
        b_long = _sample_item(
            num="597",
            matn=(
                "مَنْ سَبَّحَ اللَّهَ خَلْفَ كُلِّ صَلَاةٍ ثَلَاثًا وَثَلَاثِينَ وَحَمِدَ اللَّهَ ثَلَاثًا وَثَلَاثِينَ "
                "وَكَبَّرَ اللَّهَ ثَلَاثًا وَثَلَاثِينَ فَتِلْكَ تِسْعَةٌ وَتِسْعُونَ وَقَالَ تَمَامَ الْمِائَةِ "
                "لَا إِلَهَ إِلَّا اللَّهُ وَحْدَهُ لَا شَرِيكَ لَهُ غُفِرَتْ خَطَايَاهُ وَإِنْ كَانَتْ مِثْلَ زَبَدِ الْبَحْرِ"
            ),
        )
        # Distinct item C: must remain independent
        c_distinct = _sample_item(
            num="999",
            matn="السِّوَاكُ مَطْهَرَةٌ لِلْفَمِ مَرْضَاةٌ لِلرَّبِّ",
        )

        res = deduplicate_within_book([a1, a2, b_short, b_long, c_distinct], slug="bukhari")
        self.assertEqual(res.stats["total_folded"], 1)
        self.assertEqual(res.stats["output_count"], 4)

        by_num = {it.hadith_num: it for it in res.items}
        # Exact pair folded cleanly
        self.assertIn("1", by_num)
        self.assertNotIn("54", by_num)
        self.assertEqual(len(by_num["1"].internal_takhrij), 1)
        self.assertEqual(by_num["1"].internal_takhrij[0]["hadith_num"], "54")

        # Short + Long Ziyadah BOTH preserved (not wrongly deleted)
        self.assertIn("843", by_num)
        self.assertIn("597", by_num)
        self.assertIn("999", by_num)
        self.assertIsNone(by_num["999"].local_cluster_id)

        # Subset-superset with exact shared opening clause -> MUST preserve both AND link local_cluster_id!
        s1 = _sample_item(
            num="360",
            matn="أَنَتَوَضَّأُ مِنْ لُحُومِ الْإِبِلِ قَالَ نَعَمْ فَتَوَضَّأْ مِنْ لُحُومِ الْإِبِلِ",
        )
        s2 = _sample_item(
            num="184",
            matn=(
                "أَنَتَوَضَّأُ مِنْ لُحُومِ الْإِبِلِ قَالَ نَعَمْ فَتَوَضَّأْ مِنْ لُحُومِ الْإِبِلِ "
                "وَلَا تُصَلُّوا فِي مَبَارِكِ الْإِبِلِ فَإِنَّهَا مِنَ الشَّيَاطِينِ وَصَلُّوا فِي مَرَابِضِ الْغَنَمِ فَإِنَّهَا بَرَكَةٌ"
            ),
        )
        res2 = deduplicate_within_book([s1, s2], slug="ahmad")
        self.assertEqual(res2.stats["total_folded"], 0)
        self.assertEqual(res2.stats["output_count"], 2)
        self.assertEqual(res2.stats["local_clusters_count"], 1)
        self.assertIsNotNone(res2.items[0].local_cluster_id)
        self.assertEqual(res2.items[0].local_cluster_id, res2.items[1].local_cluster_id)

    def test_book_gate_evaluator_pass_and_markup_leak_fail(self) -> None:
        good_items = [
            _sample_item(num=str(i), matn=f"مَتْنُ حَدِيثٍ نَبَوِيٍّ شَرِيفٍ رَقْمُ {i} فِي الْعِلْمِ وَالْإِيمَانِ")
            for i in range(1, 21)
        ]
        dedupe = deduplicate_within_book(good_items, slug="bukhari")
        passed, gates = evaluate_book_gates(
            book_id=1681,
            expected_count=20,
            raw_extracted_count=20,
            accepted_items=good_items,
            dropped_items=[],
            dedupe_result=dedupe,
        )
        self.assertTrue(passed)
        self.assertEqual(len(gates), 6)

        # Inject HTML leak -> Gate 2 MUST fail
        good_items[0].matn_original = '<a href="inr://man-1">رَاوٍ</a> مَتْنٌ نَبَوِيٌّ شَرِيفٌ'
        dedupe_bad = deduplicate_within_book(good_items, slug="bukhari")
        passed_bad, gates_bad = evaluate_book_gates(
            book_id=1681,
            expected_count=20,
            raw_extracted_count=20,
            accepted_items=good_items,
            dropped_items=[],
            dedupe_result=dedupe_bad,
        )
        self.assertFalse(passed_bad)
        self.assertFalse(gates_bad[1]["passed"])  # Gate 2: Zero Markup Leak

    def test_bukhari_1681_staged_output_certified(self) -> None:
        import json
        from scripts.pipeline.common_models import STAGED_DIR
        from scripts.pipeline.parsers.p_1681_bukhari import BukhariParser

        staged = STAGED_DIR / "01_1681_bukhari.jsonl"
        if not staged.exists():
            self.skipTest("01_1681_bukhari.jsonl not staged yet")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertGreater(len(rows), 7000)
        by_num = {r["hadith_num"]: r for r in rows if r.get("hadith_num")}
        all_accounted_nums = set(by_num) | {
            str(tk.get("hadith_num")) for r in rows for tk in (r.get("internal_takhrij") or [])
        }
        # Hadith #1 (إنما الأعمال بالنيات)
        self.assertIn("1", by_num)
        self.assertIn("عُمَرَ", by_num["1"]["sahabi_name"])
        self.assertIn("إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ", by_num["1"]["matn_original"])
        self.assertNotIn("الْحُمَيْدِيُّ", by_num["1"]["matn_original"])
        # Footnote-recovered #173, inline sub-numbered #299-301, compound header #408-409, and split #352
        self.assertIn("173", all_accounted_nums)
        self.assertIn("299-301", all_accounted_nums)
        self.assertIn("408-409", all_accounted_nums)
        self.assertIn("352", all_accounted_nums)
        # Step B0 Bukhari polish invariants: #7102-7104 zero isnad leak, #99 (م) folded, tamrid muallaqat unknown, <10 empty sahabi
        self.assertIn("7102-7104", by_num)
        self.assertNotIn("حَدَّثَنَا شُعْبَةُ", by_num["7102-7104"]["matn_original"])
        self.assertNotIn("99 (م)", by_num)
        self.assertIn("99 (م)", all_accounted_nums)
        empty_musnad_sah = sum(
            1
            for r in rows
            if r["narration_type"] in ("marfu", "qudsi", "mawquf") and not r["sahabi_name"].strip()
        )
        self.assertLess(empty_musnad_sah, 10)
        tamrid_rows = [
            r
            for r in rows
            if r["narration_type"] == "muallaq" and "صيغة التمريض" in (r.get("grade_note_ar") or "")
        ]
        self.assertGreaterEqual(len(tamrid_rows), 10)
        for tr in tamrid_rows:
            self.assertEqual(tr["grade_tier"], "unknown")
        # Ensure BukhariParser is properly registered
        self.assertEqual(BukhariParser.book_id, 1681)

    def test_nasai_829_staged_output_certified(self) -> None:
        import json
        import re
        from scripts.pipeline.common_models import STAGED_DIR
        from scripts.pipeline.parsers.p_829_nasai import NasaiParser

        staged = STAGED_DIR / "05_829_nasai.jsonl"
        if not staged.exists():
            self.skipTest("05_829_nasai.jsonl not staged yet")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertGreater(len(rows), 5000)
        by_num = {r["hadith_num"]: r for r in rows if r.get("hadith_num")}

        # Hadith #1 (إنما الوضوء / الاستيقاظ من النوم)
        self.assertIn("1", by_num)
        self.assertIn("أَبِي هُرَيْرَةَ", by_num["1"]["sahabi_name"])
        self.assertIn("اسْتَيْقَظَ", by_num["1"]["matn_original"])
        self.assertNotIn("قُتَيْبَةُ", by_num["1"]["matn_original"])

        # Marginal prefixed #125 (م): clean Sahabi + Imam al-Nasa'i remark separated from Matn
        self.assertIn("125 (م)", by_num)
        self.assertEqual(by_num["125 (م)"]["sahabi_name"], "الْمُغِيرَةِ بْنِ شُعْبَةَ")
        self.assertIn("مَسَحَ عَلَى الْجَوْرَبَيْنِ", by_num["125 (م)"]["matn_original"])
        self.assertNotIn("أَبُو عَبْد", by_num["125 (م)"]["matn_original"])
        self.assertIn("تعليق النسائي:", by_num["125 (م)"]["grade_note_ar"])

        # Prefixed #318, #434 (clean of 'وجد في نسخة زيادة:'), #436, and Ziyadah-preserving #1888
        self.assertIn("318", by_num)
        self.assertIn("434", by_num)
        self.assertNotIn("وجد في نسخة زيادة", by_num["434"]["matn_original"])
        self.assertIn("436", by_num)
        self.assertIn("1888", by_num)
        self.assertIn("غَيْرَ أَنَّهُ قَالَ", by_num["1888"]["matn_original"])

        # Trailing remark with ﵀ (#4103) separated cleanly into grade_note_ar
        self.assertIn("4103", by_num)
        self.assertNotIn("أَبُو عَبْدِ الرَّحْمَنِ", by_num["4103"]["matn_original"])
        self.assertIn("شَرِيكُ بْنُ شِهَابٍ", by_num["4103"]["grade_note_ar"])

        # Multi-page stitched continuations (#4359 Ziyadah 'يُسَبِّحْنَ', #4811 Matn)
        self.assertIn("4359", by_num)
        self.assertIn("يُسَبِّحْنَ", by_num["4359"]["matn_original"])
        self.assertIn("4811", by_num)
        self.assertIn("الْمُكَاتَبُ يَعْتِقُ", by_num["4811"]["matn_original"])

        # #4813 free of Shamela <hr> Suyuti/Sindi note and inline superscript (^١)
        self.assertIn("4813", by_num)
        self.assertNotIn("السيوطي", by_num["4813"]["matn_original"])
        self.assertNotIn("السندي", by_num["4813"]["matn_original"])
        self.assertNotIn("(^", by_num["4813"]["matn_original"])

        # Narration type precision: Quran quote (#457) is marfu, true Qudsi (#2212) is qudsi,
        # Tabi'i reporting Sahabi (#4001) is mawquf, pure Tabi'i saying (#5575) is maqtu
        self.assertEqual(by_num["457"]["narration_type"], "marfu")
        self.assertEqual(by_num["2212"]["narration_type"], "qudsi")
        self.assertEqual(by_num["4001"]["narration_type"], "mawquf")
        self.assertEqual(by_num["5575"]["narration_type"], "maqtu")

        # Global cleanliness invariants across all staged Nasa'i rows
        for r in rows:
            mo = r["matn_original"]
            self.assertNotIn("<hr", mo)
            self.assertNotIn("تعليق الشاملة", mo)
            self.assertIsNone(re.search(r"\(\^[٠-٩0-9]+\)", mo))
            self.assertNotIn("ابو عبد الرحمن", r["matn_clean"])

        # Ensure NasaiParser is properly registered
        self.assertEqual(NasaiParser.book_id, 829)

    def test_risalah_base_footnote_stitching_and_verdict_rules(self) -> None:
        from scripts.pipeline.parsers.p_risalah_base import (
            classify_arnaut_verdict,
            split_risalah_page,
            stitch_risalah_footnotes,
        )

        # 1. Underscore split + dot-filler stripping + html.unescape(&quot;)
        body, fn = split_risalah_page(
            '. . . . . . . . . . .\n_________\n=وأخرجه مسلم &quot;صحيح&quot;.'
        )
        self.assertEqual(body, "")
        self.assertIn('"صحيح"', fn)

        # 2. Double-<hr> page (p2846 pattern): decorative <hr> before <span> stays in body,
        #    last <hr> before footnote prose splits cleanly!
        b2, f2 = split_risalah_page(
            '٣٣٨١ - نص.\n<hr>\n<span data-type="title">باب</span>\n٣٣٨٢ - حدَّثنا...\n<hr>\n= وأخرجه النسائي.'
        )
        self.assertIn("٣٣٨٢", b2)
        self.assertNotIn("<hr", b2)
        self.assertTrue(f2.startswith("= وأخرجه"))

        # 3. Multi-page footnote stitching across '=' and unmarked continuation
        fn_map = stitch_risalah_footnotes(
            [
                (140, "(^١) إسناده صحيح.="),
                (141, "=وأخرجه البخاري.\n(^١) إسناده حسن.\n(^٢) حديث حسن، وهذا إسناد ضعيف."),
                (142, "تكملة بلا علامة."),
            ],
            marker_style="caret",
        )
        self.assertIn("البخاري", fn_map[(140, 1)])
        self.assertIn("تكملة بلا علامة", fn_map[(141, 2)])

        # 4. Compound verdict ('حديث حسن، وهذا إسناد ضعيف') MUST be 'hasan', NEVER dropped!
        v_comp = classify_arnaut_verdict(
            ["حديث حسن، وهذا إسناد ضعيف لإبهام الرجل الراوي عن ابن عمر."]
        )
        self.assertEqual(v_comp.grade_tier, "hasan")

        # 5. 'حديث صحيح، وهذا إسناد رجاله ثقات لكنه مرسل' MUST remain 'sahih'!
        v_mursal_sahih = classify_arnaut_verdict(
            ["حديث صحيح، وهذا إسناد رجاله ثقات لكنه مرسل، وقد روي موصولًا."]
        )
        self.assertEqual(v_mursal_sahih.grade_tier, "sahih")

        # 6. Weak opening + 'وفي الباب عن ابن عباس... وصححه ابن حبان' MUST stay daif_consensus
        #    (stop scanning before 'وفي الباب' so another Sahabi's hadith doesn't contaminate!)
        v_wafi_bab = classify_arnaut_verdict(
            [
                "إسناده ضعيف لضعف فلان.\n"
                "وفي الباب عن ابن عباس عند ابن ماجه، وإسناده حسن، وصححه ابن حبان (١٧٥٧)."
            ]
        )
        self.assertEqual(v_wafi_bab.grade_tier, "daif_consensus")

        # 7. Weak opening + authentication of THIS hadith (before 'وفي الباب') MUST be mukhtalaf
        #    with <= 3 weakeners!
        v_mukh = classify_arnaut_verdict(
            [
                "إسناده ضعيف، ابن جريج مدلس ورواه بالعنعنة. "
                "وضعفه البخاري والنسائي والدارقطني والبيهقي، وصححه الترمذي وابن حبان وابن التركماني."
            ],
            compiler_remark="قال أبو داود: هذا حديث منكر.",
        )
        self.assertEqual(v_mukh.grade_tier, "mukhtalaf")
        self.assertIn("الترمذي", v_mukh.grade_authenticated_by)
        self.assertIn("ابن حبان", v_mukh.grade_authenticated_by)
        self.assertLessEqual(len(v_mukh.grade_weakened_list), 3)

        # 8. OCR typos ('إسناده صحح', 'حديت صحيح', 'إشاده صحيح', 'إسناده ضيف') handled cleanly
        self.assertEqual(classify_arnaut_verdict(["إسناده صحح. مالك ثقة."]).grade_tier, "sahih")
        self.assertEqual(classify_arnaut_verdict(["حديت صحيح."]).grade_tier, "sahih")
        self.assertEqual(classify_arnaut_verdict(["إشاده صحيح."]).grade_tier, "sahih")
        self.assertEqual(classify_arnaut_verdict(["إسناده ضيف لضعف فلان."]).grade_tier, "daif_consensus")

        # 9. Cross-reference 'إسناده كسابقه' inherits from prev_verdict
        v_prev = classify_arnaut_verdict(["إسناده صحيح."])
        v_inh = classify_arnaut_verdict(["إسناده كسابقه."], prev_verdict=v_prev)
        self.assertEqual(v_inh.grade_tier, "sahih")
        self.assertTrue(v_inh.needs_prev_inherit)

        # 10. Wave-2 Ibn Majah additions: Quranic ﴿...(١)...﴾ protection, 'إسناده تالف', OCR typos, Busiri/Tirmidhi mukhtalaf
        from scripts.pipeline.parsers.p_risalah_base import (
            extract_page_markers_from_text,
            strip_body_footnote_markers,
        )

        q_line = 'يَقْرَأُ: ﴿وَالطُّورِ (١) وَكِتَابٍ مَسْطُورٍ (٢)﴾ (١).'
        q_fn_map = {(2100, 1): "إسناده صحيح.", (2100, 2): "إسناده حسن."}
        q_refs = extract_page_markers_from_text(q_line, 2100, q_fn_map, marker_style="paren")
        self.assertEqual(q_refs, [(2100, 1)])
        q_stripped = strip_body_footnote_markers(q_line, paren_marker_nums={1, 2})
        self.assertIn("﴿وَالطُّورِ (١) وَكِتَابٍ مَسْطُورٍ (٢)﴾", q_stripped)
        self.assertTrue(q_stripped.endswith("﴾."))

        self.assertEqual(classify_arnaut_verdict(["إسناده تالف بمرة، فلان متروك."]).grade_tier, "daif_consensus")
        self.assertEqual(classify_arnaut_verdict(["إسناده ضجف جدًا، فلان متروك."]).grade_tier, "daif_consensus")
        self.assertEqual(classify_arnaut_verdict(["إسناده ضعف لضعف فلان."]).grade_tier, "daif_consensus")
        self.assertEqual(classify_arnaut_verdict(["إساده صحيح."]).grade_tier, "sahih")
        self.assertEqual(classify_arnaut_verdict(["حديث صيحح، وهذا إسناد ضعيف."]).grade_tier, "sahih")

        v_busiri = classify_arnaut_verdict(
            ['إسناده ضعيف لجهالة فلان. وذهل البوصيري في "مصباح الزجاجة" فصحح الإسناد.']
        )
        self.assertEqual(v_busiri.grade_tier, "mukhtalaf")
        self.assertIn("البوصيري", v_busiri.grade_authenticated_by)

        v_tirm_long = classify_arnaut_verdict(
            ['إسناده ضعيف لجهالة فلان. وأخرجه الترمذي (٢٣١١) من طريق عبد العزيز الدراوردي، بهذا الإسناد. وقال: هذا حديث حسن!']
        )
        self.assertEqual(v_tirm_long.grade_tier, "mukhtalaf")
        self.assertIn("الترمذي", v_tirm_long.grade_authenticated_by)

    def test_abudawud_117359_staged_output_certified(self) -> None:
        import json
        import re
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE
        from scripts.pipeline.common_models import STAGED_DIR
        from scripts.pipeline.parsers.p_117359_abudawud import AbuDawudParser

        staged = STAGED_DIR / "03_117359_abudawud.jsonl"
        dropped = STAGED_DIR / "03_117359_abudawud_dropped.jsonl"
        if not staged.exists():
            self.skipTest("03_117359_abudawud.jsonl not staged yet")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped_rows = [json.loads(line) for line in dropped.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertGreater(len(rows), 4400)
        self.assertGreater(len(dropped_rows), 600)

        by_num = {r["hadith_num"]: r for r in rows if r.get("hadith_num")}
        dropped_by_num = {r["hadith_num"]: r for r in dropped_rows if r.get("hadith_num")}

        # Hadith #1 (المغيرة بن شعبة — كان إذا ذهب المذهب أبعد)
        self.assertIn("1", by_num)
        self.assertIn("المغيرة", by_num["1"]["sahabi_name"])
        self.assertEqual(by_num["1"]["grade_tier"], "sahih")

        # Compound verdict #14 MUST stay in staged as 'hasan' (not confused by Abu Dawud's remark footnote!)
        self.assertIn("14", by_num)
        self.assertEqual(by_num["14"]["grade_tier"], "hasan")
        self.assertIn("ابن عمر", by_num["14"]["sahabi_name"])

        # Golden Test #184 (الوضوء من لحوم الإبل — البراء بن عازب)
        self.assertIn("184", by_num)
        self.assertEqual(by_num["184"]["grade_tier"], "sahih")
        self.assertIn("البراء", by_num["184"]["sahabi_name"])
        self.assertIn("لُحومِ الإبلِ", by_num["184"]["matn_original"])

        # Typo-repaired & span-repaired numbers (#18, #1114, #1812, #2512, #3145, #5274)
        for hn in ("18", "1114", "1812", "2512", "3145", "5274"):
            self.assertIn(hn, by_num, f"Expected repaired #{hn} in staged Abu Dawud")
        # #1114 chapter must be clean of broken '(¬<span ...>٢).' artifact
        self.assertNotIn("٢).", by_num["1114"]["chapter_ar"])
        # #5274 (يقول الله عز وجل: يؤذيني ابن آدم...) must be Qudsi
        self.assertEqual(by_num["5274"]["narration_type"], "qudsi")

        # #593 (وفي الباب عن ابن عباس...) must stay quarantined as daif_consensus
        self.assertIn("593", dropped_by_num)
        self.assertEqual(dropped_by_num["593"]["grade_tier"], "daif_consensus")

        # #1026 ('حديث صحيح، وهذا إسناد رجاله ثقات لكنه مرسل') must stay in staged as sahih
        self.assertIn("1026", by_num)
        self.assertEqual(by_num["1026"]["grade_tier"], "sahih")

        # Global cleanliness invariants across ALL staged Abu Dawud rows
        for r in rows:
            mo = r["matn_original"]
            self.assertNotEqual(r["grade_tier"], "daif_consensus")
            self.assertNotIn("_________", mo)
            self.assertNotIn("<hr", mo)
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("¬", mo)
            self.assertIsNone(re.search(r"\(\^[٠-٩0-9]+\)", mo))
            self.assertIsNone(ISNAD_LEAK_RE.search(r["matn_clean"][:80]), f"Isnad leak in #{r['hadith_num']}")
            if r["grade_tier"] == "mukhtalaf":
                self.assertTrue(r["grade_authenticated_by"].strip())
                self.assertGreaterEqual(len(r["grade_weakened_list"]), 1)
                self.assertLessEqual(len(r["grade_weakened_list"]), 3)

        self.assertEqual(AbuDawudParser.book_id, 117359)

    def test_ibnmajah_98138_staged_output_certified(self) -> None:
        import json
        import re
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE
        from scripts.pipeline.common_models import STAGED_DIR
        from scripts.pipeline.parsers.p_98138_ibnmajah import IbnMajahParser

        staged = STAGED_DIR / "06_98138_ibnmajah.jsonl"
        dropped = STAGED_DIR / "06_98138_ibnmajah_dropped.jsonl"
        if not staged.exists():
            self.skipTest("06_98138_ibnmajah.jsonl not staged yet")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped_rows = [json.loads(line) for line in dropped.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertGreater(len(rows), 3400)
        self.assertGreater(len(dropped_rows), 750)

        by_num = {r["hadith_num"]: r for r in rows if r.get("hadith_num")}
        dropped_by_num = {r["hadith_num"]: r for r in dropped_rows if r.get("hadith_num")}

        # Hadith #1 (أبو هريرة — ما أمرتكم به فخذوه)
        self.assertIn("1", by_num)
        self.assertIn("هُرَيرة", by_num["1"]["sahabi_name"])
        self.assertEqual(by_num["1"]["grade_tier"], "sahih")

        # Asterisked Qattan Zawa'id (*451, *988), repaired OCR typos (#945, #1458), stray punct (#1840, #4142), final #4341
        for hn in ("451", "945", "988", "1458", "1840", "4142", "4228", "4256", "4341"):
            self.assertIn(hn, by_num, f"Expected #{hn} in staged Ibn Majah")

        # #4256 (Tahwil / 'قال الزهري: وحدثني...') extracts Abu Hurayrah cleanly
        self.assertIn("هُرَيْرَة", by_num["4256"]["sahabi_name"])

        # #4228 retains full Matn (2nd #4228 'نحوه' folded into internal_takhrij)
        self.assertIn("مَثَلُ هَذِهِ الْأُمَّةِ", by_num["4228"]["matn_original"])

        # #2961 (p2100 Surah al-Tur) MUST preserve Quranic verse numbers (١) and (٢) inside ﴿...﴾!
        self.assertIn("2961", by_num)
        self.assertIn("﴿وَالطُّورِ (١) وَكِتَابٍ مَسْطُورٍ (٢)﴾", by_num["2961"]["matn_original"])

        # #3660 (م) inherits Sahabi & marfu from #3660
        self.assertIn("3660 (م)", by_num)
        self.assertEqual(by_num["3660 (م)"]["narration_type"], "marfu")
        self.assertIn("هُرَيْرَة", by_num["3660 (م)"]["sahabi_name"])

        # Mukhtalaf protection: Tirmidhi (#149, #4043, #4083), Busiri (#3368), Albani (#3702), Ibn Khuzaymah (#922)
        for hn, scholar in (("149", "الترمذي"), ("922", "ابن خزيمة"), ("3368", "البوصيري"), ("3702", "الألباني"), ("4043", "الترمذي"), ("4083", "الترمذي")):
            self.assertIn(hn, by_num, f"Expected mukhtalaf #{hn} in staged Ibn Majah")
            self.assertEqual(by_num[hn]["grade_tier"], "mukhtalaf")
            self.assertIn(scholar, by_num[hn]["grade_authenticated_by"])

        # Unnumbered #1293 recovered (weak / in dropped or mukhtalaf -> actually Ibn Khuzaymah #1469!)
        self.assertTrue("1293" in by_num or "1293" in dropped_by_num)

        # True consensus-weak / talif quarantined cleanly (#74, #75, #3326)
        for hn in ("74", "75", "3326"):
            self.assertIn(hn, dropped_by_num)
            self.assertEqual(dropped_by_num[hn]["grade_tier"], "daif_consensus")

        # Global cleanliness invariants across ALL staged Ibn Majah rows
        for r in rows:
            mo = r["matn_original"]
            self.assertNotEqual(r["grade_tier"], "daif_consensus")
            self.assertNotIn("_________", mo)
            self.assertNotIn("<hr", mo)
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("تم الجزء", mo)
            self.assertNotIn("* * *", mo)
            mo_no_q = re.sub(r"﴿[^﴾]*﴾", " ", mo)
            self.assertIsNone(re.search(r"\([٠-٩0-9]{1,2}\)", mo_no_q), f"Stray paren marker in #{r['hadith_num']}")
            self.assertIsNone(ISNAD_LEAK_RE.search(r["matn_clean"][:80]), f"Isnad leak in #{r['hadith_num']}")
            if r["grade_tier"] == "mukhtalaf":
                self.assertTrue(r["grade_authenticated_by"].strip())
                self.assertGreaterEqual(len(r["grade_weakened_list"]), 1)
                self.assertLessEqual(len(r["grade_weakened_list"]), 3)

        self.assertEqual(IbnMajahParser.book_id, 98138)

    def test_tirmidhi_1363_dual_grading_and_rules(self) -> None:
        from scripts.pipeline.parsers.p_1363_tirmidhi import (
            _reconcile_tirmidhi_and_arnaut,
            classify_tirmidhi_inline_verdict,
        )
        from scripts.pipeline.parsers.p_risalah_base import ArnautVerdict

        # Inline verdict tier classification
        tier, _ = classify_tirmidhi_inline_verdict("هذا حديث حسن صحيح.\nوفي الباب عن علي.")
        self.assertEqual(tier, "sahih")
        tier, _ = classify_tirmidhi_inline_verdict("حديث أبي قتادة حديث حسن غريب.")
        self.assertEqual(tier, "hasan")
        tier, _ = classify_tirmidhi_inline_verdict("هذا حديث غريب لا نعرفه إلا من هذا الوجه.")
        self.assertEqual(tier, "gharib_only")
        tier, _ = classify_tirmidhi_inline_verdict("هذا حديث منكر لا يصح، وليس إسناده بالقوي.")
        self.assertEqual(tier, "weak")
        tier, _ = classify_tirmidhi_inline_verdict("وفي الباب عن عمر وعائشة. والعمل على هذا عند أهل العلم.")
        self.assertEqual(tier, "none")

        # Dual-grading reconciliation: Arna'ut weak + Tirmidhi hasan/sahih -> MUKHTALAF rescue!
        weak_arnaut = ArnautVerdict(
            grade_tier="daif_consensus",
            grade_weakened_list=["شعيب الأرنؤوط"],
            grade_note_ar="إسناده ضعيف",
            drop_reason="explicit_weak:arnaut",
        )
        rescued = _reconcile_tirmidhi_and_arnaut(weak_arnaut, "hasan", "هذا حديث حسن غريب.")
        self.assertEqual(rescued.grade_tier, "mukhtalaf")
        self.assertIn("الترمذي", rescued.grade_authenticated_by)
        self.assertIn("شعيب الأرنؤوط", rescued.grade_weakened_list)
        self.assertEqual(rescued.drop_reason, "")

        # Plain 'غريب' alone WITHOUT 'حسن'/'صحيح' is NOT an authentication -> stays daif_consensus
        stays_weak = _reconcile_tirmidhi_and_arnaut(weak_arnaut, "gharib_only", "هذا حديث غريب.")
        self.assertEqual(stays_weak.grade_tier, "daif_consensus")

        # Arna'ut weak + Tirmidhi weak -> daif_consensus recording both weakeners
        both_weak = _reconcile_tirmidhi_and_arnaut(weak_arnaut, "weak", "هذا حديث منكر.")
        self.assertEqual(both_weak.grade_tier, "daif_consensus")
        self.assertIn("شعيب الأرنؤوط", both_weak.grade_weakened_list)
        self.assertIn("الترمذي", both_weak.grade_weakened_list)

    def test_tirmidhi_1363_staged_output_certified(self) -> None:
        import json
        import re
        from pathlib import Path
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE
        from scripts.pipeline.parsers.p_1363_tirmidhi import TirmidhiParser

        staged = Path("data/staged/04_1363_tirmidhi.jsonl")
        dropped_path = Path("data/staged/04_1363_tirmidhi_dropped.jsonl")
        self.assertTrue(staged.exists(), "Run book_gate_runner --book 1363 first")
        self.assertTrue(dropped_path.exists(), "Expected Tirmidhi dropped quarantine file")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped = [json.loads(line) for line in dropped_path.read_text(encoding="utf-8").splitlines() if line.strip()]

        self.assertGreaterEqual(len(rows), 3300)
        self.assertGreaterEqual(len(dropped), 350)

        by_num = {r["hadith_num"]: r for r in rows}
        dropped_by_num = {r["hadith_num"]: r for r in dropped}

        # Exact 1..4300 accountability across staged + dropped + internal_takhrij (folded stubs & dedupe)
        accounted: set[int] = set()
        for r in rows + dropped:
            m = re.match(r"^(\d+)", str(r["hadith_num"]))
            if m:
                accounted.add(int(m.group(1)))
            for tk in r.get("internal_takhrij") or []:
                m2 = re.match(r"^(\d+)", str(tk.get("hadith_num", "")))
                if m2:
                    accounted.add(int(m2.group(1)))
        missing = [n for n in range(1, 4301) if n not in accounted]
        self.assertEqual(missing, [], f"Missing Tirmidhi hadith numbers: {missing[:10]}")

        # Opening #1 (Ibn Umar, sahih, Kitab al-Taharah) & #10 (Abu Qatadah, hasan)
        self.assertIn("1", by_num)
        self.assertIn("عُمر", by_num["1"]["sahabi_name"])
        self.assertEqual(by_num["1"]["grade_tier"], "sahih")
        self.assertIn("أبواب الطَّهارة", by_num["1"]["chapter_ar"])
        self.assertEqual(by_num["10"]["grade_tier"], "hasan")

        # Dual-grading mukhtalaf rescues (Tirmidhi authenticates/improves vs Arna'ut weakens)
        for hn in ("33", "145", "297"):
            self.assertIn(hn, by_num, f"Expected mukhtalaf #{hn} rescued in staged Tirmidhi")
            self.assertEqual(by_num[hn]["grade_tier"], "mukhtalaf")
            self.assertIn("الترمذي", by_num[hn]["grade_authenticated_by"])
            self.assertIn("شعيب الأرنؤوط", by_num[hn]["grade_weakened_list"])

        # Key structural edge cases: #80 (no premature split on 'قال سفيان: وحدثنا'), #180 (Book of Salah),
        # #390 (Abu al-Darda direct narrative), #1234/#1235/#1236 (Zaynab triad shared footnote),
        # #1513/#2135/#3151 ('سألت <صحابي> عن <موضوع>'), #3184 (authentic Qudsi), #3606 (NOT false Qudsi!),
        # #3634 (Ashab al-Ukhdud inherits Suhayb, NOT false Qudsi!), #4093 (م), #4300
        self.assertEqual(by_num["80"]["grade_tier"], "sahih")
        self.assertIn("جابر", by_num["80"]["sahabi_name"])
        self.assertIn("أبواب الصلاة عن رسول الله", by_num["180"]["chapter_ar"])
        self.assertIn("الدَّرْدَاء", by_num["390"]["sahabi_name"])
        for hn in ("1234", "1235", "1236"):
            self.assertEqual(by_num[hn]["grade_tier"], "sahih")
        self.assertIn("فَضالَة", by_num["1513"]["sahabi_name"])
        self.assertIn("عَائشة", by_num["2135"]["sahabi_name"])
        self.assertIn("عائشة", by_num["3151"]["sahabi_name"])
        self.assertEqual(by_num["3184"]["narration_type"], "qudsi")
        self.assertEqual(by_num["3606"]["narration_type"], "marfu")
        self.assertEqual(by_num["3634"]["narration_type"], "marfu")
        self.assertIn("صُهَيب", by_num["3634"]["sahabi_name"])
        self.assertIn("4093 (م)", by_num)
        self.assertIn("4300", by_num)

        # True consensus-weak quarantined cleanly (#54/1, #437, #983, #4080 (م))
        for hn in ("54/1", "437", "983", "4080 (م)"):
            self.assertIn(hn, dropped_by_num, f"Expected #{hn} in dropped quarantine")
            self.assertEqual(dropped_by_num[hn]["grade_tier"], "daif_consensus")

        # Global cleanliness invariants across ALL staged Tirmidhi rows
        for r in rows:
            mo = r["matn_original"]
            self.assertNotEqual(r["grade_tier"], "daif_consensus")
            self.assertNotIn("_________", mo)
            self.assertNotIn("<span", mo)
            self.assertNotIn("&quot;", mo)
            self.assertIsNone(re.search(r"\(\^[٠-٩0-9]{1,2}\)", mo), f"Stray caret marker in #{r['hadith_num']}")
            self.assertIsNone(ISNAD_LEAK_RE.search(r["matn_clean"][:80]), f"Isnad leak in #{r['hadith_num']}")
            self.assertNotIn("﴿", r["sahabi_name"], f"Quran bracket in sahabi_name #{r['hadith_num']}")
            self.assertFalse(r["chapter_ar"].startswith("["), f"Unbalanced '[' in chapter_ar #{r['hadith_num']}")
            if r["grade_tier"] == "mukhtalaf":
                self.assertTrue(r["grade_authenticated_by"].strip())
                self.assertGreaterEqual(len(r["grade_weakened_list"]), 1)
                self.assertLessEqual(len(r["grade_weakened_list"]), 3)

        self.assertEqual(TirmidhiParser.book_id, 1363)

    def test_ahmad_25794_parser_helpers_and_rules(self) -> None:
        from scripts.pipeline.parsers.p_25794_ahmad import (
            QUDSI_UNVOC_RE,
            QURAN_PLACEHOLDER_RE,
            _extract_ahmad_cross_ref_num,
            _extract_individual_sahabi_from_chapter,
            _preprocess_ahmad_footnote,
        )
        from scripts.pipeline.common_arabic import ARABIC_CHAR_MAP, expand_islamic_ligatures, strip_diacritics

        # 1. Collective / regional / unnamed Musnad headings MUST NEVER leak into sahabi_name fallback!
        for collective_ch in (
            "مُسْنَدُ الْمَكِّيِّينَ",
            "مُسْنَدُ الشَّامِيِّينَ",
            "مُسْنَدُ الْأَنْصَارِ",
            "مُسْنَدُ الْقَبَائِلِ",
            "مُسْنَدُ النِّسَاءِ",
            "أَحَادِيثُ رِجَالٍ مِنْ أَصْحَابِ النَّبِيِّ ﷺ",
            "أَحَادِيثُ رِجَالٍ مِنْ أَصْحَابِ النَّبِيِّ ﷺ > حَدِيثُ رَجُلٍ",
            "أَحَادِيثُ رِجَالٍ مِنْ أَصْحَابِ النَّبِيِّ ﷺ > حَدِيثُ عُمَرَ بْنِ ثَابِتٍ الْأَنْصَارِيِّ عَنْ بَعْضِ أَصْحَابِ النَّبِيِّ ﷺ",
        ):
            self.assertEqual(
                _extract_individual_sahabi_from_chapter(collective_ch),
                "",
                f"Collective heading leaked into sahabi_name: {collective_ch}",
            )

        # 2. Individual Musnad headings extract clean vocalized Sahabi (stripping Taraddi & 'عن النبي ﷺ')
        self.assertEqual(
            _extract_individual_sahabi_from_chapter(
                "وَمِنْ مُسْنَدِ بَنِي هَاشِمٍ > مُسْنَدُ عَبْدِ اللهِ بْنِ الْعَبَّاسِ بْنِ عَبْدِ المُطَّلِبِ، عَنِ النَّبِيِّ ﷺ"
            ),
            "عَبْدِ اللهِ بْنِ الْعَبَّاسِ بْنِ عَبْدِ المُطَّلِبِ",
        )
        self.assertEqual(
            _extract_individual_sahabi_from_chapter(
                "مُسْنَدُ الْمُكْثِرِينَ مِنَ الصَّحَابَةِ > مُسْنَدُ أَنَسِ بْنِ مَالِكٍ رَضِيَ اللهُ تَعَالَى عَنْهُ"
            ),
            "أَنَسِ بْنِ مَالِكٍ",
        )
        self.assertEqual(
            _extract_individual_sahabi_from_chapter(
                "مُسْنَدُ الْبَصْرِيِّينَ > زِيَادَةٌ فِي حَدِيثِ عَبْدِ الرَّحْمَنِ بْنِ سَمُرَةَ"
            ),
            "عَبْدِ الرَّحْمَنِ بْنِ سَمُرَةَ",
        )

        # 3. Footnote OCR typo normalization ('(١٥ لفظ...', '٣١) حديث...', '٤) إسناده...', inline '(٢) لفظة:')
        fn_fixed = _preprocess_ahmad_footnote(
            '(١) في (ق): بالله. (٢) لفظة: " معه " ليست في (ق).\n'
            '٣١) حديث صحيح.\n'
            '٤) إسناده صحيح.\n'
            '(١٥ لفظ: "نمشي" ليس في (س).'
        )
        self.assertIn("\n(٢) لفظة:", fn_fixed)
        self.assertIn("(٣) حديث صحيح", fn_fixed)
        self.assertIn("(٤) إسناده صحيح", fn_fixed)
        self.assertIn("(٥) لفظ:", fn_fixed)

        # 4. Same-book cross-reference extraction (allows 'غير شيخ أحمد', rejects external books!)
        self.assertEqual(
            _extract_ahmad_cross_ref_num("هو مكرر الحديث (٢٤٩١٦)، غير شيخ أحمد، فهو هنا هشام بن سعيد."),
            24916,
        )
        self.assertEqual(
            _extract_ahmad_cross_ref_num("سلف الكلام على هذا الحديث في الرواية السالفة برقم (١٩٥٢٨) ."),
            19528,
        )
        self.assertIsNone(
            _extract_ahmad_cross_ref_num('وأخرجه البخاري (١٢٦٤) ومسلم (٩٤١) من طريق مالك.')
        )

        # 5. Qudsi precision: genuine Qudsi matches, Quranic references & narrative mentions do NOT
        def _is_qudsi(txt: str) -> bool:
            no_q = QURAN_PLACEHOLDER_RE.sub(" __QURAN__ ", txt)
            u = strip_diacritics(expand_islamic_ligatures(no_q)).translate(ARABIC_CHAR_MAP)
            return bool(QUDSI_UNVOC_RE.search(u))

        self.assertTrue(_is_qudsi('قَالَ رَسُولُ اللهِ ﷺ: " قَالَ اللهُ ﷿: أَنَا الرَّحْمَنُ خَلَقْتُ الرَّحِمَ "'))
        self.assertFalse(_is_qudsi('يَقُولُ اللهُ تَعَالَى فِي كِتَابِهِ: ﴿وَإِنْ خِفْتُمْ شِقَاقَ بَيْنِهِمَا﴾'))
        self.assertFalse(_is_qudsi('فِي الْمَنْزِلَةِ الَّتِي قَالَ اللهُ ﷿، قَدْ ضَاقَتْ عَلَيْنَا الْأَرْضُ'))
        self.assertFalse(_is_qudsi('وَلَكِنْ مَا قُلْتُ لَكُمْ قَالَ اللهُ ﷿ فَلَنْ أَكْذِبَ عَلَى اللهِ'))

    def test_ahmad_25794_staged_output_certified(self) -> None:
        import json
        import re
        from pathlib import Path
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_25794_ahmad import (
            AhmadParser,
            COLLECTIVE_HEADING_RE,
            QURAN_PLACEHOLDER_RE,
            _extract_individual_sahabi_from_chapter,
        )

        staged = Path("data/staged/08_25794_ahmad.jsonl")
        dropped_path = Path("data/staged/08_25794_ahmad_dropped.jsonl")
        self.assertTrue(staged.exists(), "Run book_gate_runner --book 25794 first")
        self.assertTrue(dropped_path.exists(), "Expected Ahmad dropped quarantine file")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped = [json.loads(line) for line in dropped_path.read_text(encoding="utf-8").splitlines() if line.strip()]

        self.assertGreaterEqual(len(rows), 21000)
        self.assertGreaterEqual(len(dropped), 2500)

        by_num = {r["hadith_num"]: r for r in rows}
        dropped_by_num = {r["hadith_num"]: r for r in dropped}

        # Exact 1..27,647 accountability across staged + dropped + internal_takhrij (folded stubs, placeholders & dedupe)
        accounted: set[int] = set()
        def _mark_num(h: str) -> None:
            m = re.match(r"^(\d+)(?:-(\d+))?", str(h))
            if m:
                n1 = int(m.group(1))
                accounted.add(n1)
                if m.group(2):
                    for k in range(n1, int(m.group(2)) + 1):
                        accounted.add(k)

        for r in rows + dropped:
            _mark_num(r["hadith_num"])
            for tk in r.get("internal_takhrij") or []:
                _mark_num(tk.get("hadith_num", ""))
        missing = [n for n in range(1, 27648) if n not in accounted]
        self.assertEqual(missing, [], f"Missing Musnad Ahmad hadith numbers: {missing[:15]}")

        # Opening #1 (Abu Bakr), #14 (Fatimah/Abu Bakr hasan), unnumbered recoveries (#5632, #9126, #18028),
        # compound (#9936-9937), letter-slash (#11073/ب), colon-inline (#26404), final (#27647)
        self.assertIn("1", by_num)
        self.assertEqual(by_num["1"]["grade_tier"], "sahih")
        self.assertIn("14", by_num)
        self.assertEqual(by_num["14"]["grade_tier"], "hasan")
        for hn in ("5632", "9126", "9936-9937", "11073/ب", "18028", "18595", "26404", "27647"):
            self.assertIn(hn, by_num, f"Expected #{hn} in staged Musnad Ahmad")
            self.assertEqual(by_num[hn]["grade_tier"], "sahih")

        # Golden camel-meat / mabarik al-ibil hadiths preserved as sahih
        for hn in ("18538", "18703", "19096", "20909", "20957"):
            self.assertIn(hn, by_num, f"Expected golden camel-meat #{hn} in staged Musnad Ahmad")
            self.assertEqual(by_num[hn]["grade_tier"], "sahih")

        # Qudsi precision: #1681 (أنا الرحمن) is qudsi; Quranic/narrative mentions (#656, #1399, #1853, #27175) are NOT qudsi
        self.assertEqual(by_num["1681"]["narration_type"], "qudsi")
        for hn in ("656", "1399", "1853", "27175"):
            if hn in by_num:
                self.assertNotEqual(by_num[hn]["narration_type"], "qudsi", f"False qudsi on #{hn}")

        # Rescued Arna'ut self-upgrades (#4818, #21131, #22330) MUST stay in accepted (staged or folded), NEVER dropped!
        folded_in_staged: set[str] = {
            str(tk.get("hadith_num", ""))
            for r in rows
            for tk in (r.get("internal_takhrij") or [])
        }
        for hn in ("4818", "21131", "22330"):
            self.assertNotIn(hn, dropped_by_num, f"False drop on self-upgraded #{hn}")
            self.assertTrue(
                hn in by_num or hn in folded_in_staged,
                f"Expected self-upgraded #{hn} in staged Musnad Ahmad (standalone or folded)",
            )

        # Unnamed-Sahabi narrations (#18074, #20288, #23497, #23672) preserve actual description & clean Matn start
        self.assertEqual(by_num["18074"]["sahabi_name"], "مَنْ رَأَى النَّبِيَّ ﷺ")
        self.assertTrue(by_num["18074"]["matn_original"].startswith("رَأَى:"))
        self.assertEqual(by_num["20288"]["sahabi_name"], "رَجُلٌ مِنْ بَنِي سَلِيطٍ")
        self.assertTrue(by_num["20288"]["matn_original"].startswith("قَالَ: رُفِعْتُ إِلَى رَسُولِ اللهِ ﷺ"))
        self.assertEqual(by_num["23497"]["sahabi_name"], "رَجُلٌ مِنْ أَصْحَابِ النَّبِيِّ ﷺ")
        self.assertTrue(by_num["23497"]["matn_original"].startswith("قَالَ: قَامَ فِينَا"))
        self.assertEqual(by_num["23672"]["sahabi_name"], "بَعْضُ أَصْحَابِ النَّبِيِّ ﷺ")
        self.assertTrue(by_num["23672"]["matn_original"].startswith("أَنَّ رَسُولَ اللهِ ﷺ"))

        # True consensus-weak quarantined cleanly (#519, #1539, #14324)
        for hn in ("519", "1539", "14324"):
            self.assertIn(hn, dropped_by_num, f"Expected #{hn} in dropped quarantine")
            self.assertEqual(dropped_by_num[hn]["grade_tier"], "daif_consensus")

        # Global cleanliness invariants across ALL 21,640 staged Musnad Ahmad rows
        for r in rows:
            mo = r["matn_original"]
            self.assertNotEqual(r["grade_tier"], "daif_consensus")
            self.assertGreaterEqual(len(normalize_ar(mo).split()), 2, f"Empty matn in #{r['hadith_num']}")
            self.assertNotIn("_________", mo)
            self.assertNotIn("<span", mo)
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("@@TITLE", mo)
            mo_no_q = QURAN_PLACEHOLDER_RE.sub(" ", mo)
            self.assertIsNone(re.search(r"\([٠-٩0-9]{1,2}\)", mo_no_q), f"Stray paren marker in #{r['hadith_num']}")
            self.assertIsNone(ISNAD_LEAK_RE.search(r["matn_clean"][:80]), f"Isnad leak in #{r['hadith_num']}")
            self.assertNotIn("رضي الله", normalize_ar(r["sahabi_name"]), f"Taraddi leaked in sahabi #{r['hadith_num']}")
            # Collective chapter headings MUST NEVER leak into sahabi_name fallback
            if r["sahabi_name"]:
                ms = _extract_individual_sahabi_from_chapter(r["chapter_ar"])
                if ms:
                    self.assertFalse(COLLECTIVE_HEADING_RE.search(normalize_ar(ms)))
            if r["grade_tier"] == "mukhtalaf":
                self.assertTrue(r["grade_authenticated_by"].strip())
                self.assertGreaterEqual(len(r["grade_weakened_list"]), 1)
                self.assertLessEqual(len(r["grade_weakened_list"]), 3)

        self.assertEqual(AhmadParser.book_id, 25794)

    def test_muslim_1727_parser_helpers_and_rules(self) -> None:
        from scripts.pipeline.common_arabic import ARABIC_CHAR_MAP, expand_islamic_ligatures, strip_diacritics
        from scripts.pipeline.parsers.p_1727_muslim import (
            QUDSI_UNVOC_RE,
            QURAN_PLACEHOLDER_RE,
            _clean_sahabi,
            _extract_muslim_sahabi_and_matn,
            _is_pure_ref_only_matn,
            _separate_trailing_muslim_remark,
        )

        # 1. Trailing Imam Muslim remark separation vs inline isnad gloss & narrator Muslim al-Qurri
        b1, r1 = _separate_trailing_muslim_remark(
            'إن رسول الله ﷺ قال: "يُوشِكُ أَنْ يُصَلِّيَ أَحَدُكُمُ الصُّبْحَ أَرْبَعًا". '
            'قَالَ الْقَعْنَبِيُّ: عَبْدُ اللَّهِ بْنُ مالك بن بُحَيْنَةَ عَنْ أَبِيهِ. '
            '(قَالَ أَبُو الْحُسَيْنِ مُسْلِمٌ) وَقَوْلُهُ: عَنْ أَبِيهِ، فِي هَذَا الْحَدِيثِ، خَطَأٌ.'
        )
        self.assertIn("أَرْبَعًا", b1)
        self.assertNotIn("أَبُو الْحُسَيْنِ", b1)
        self.assertIn("خَطَأٌ", r1)

        b2, r2 = _separate_trailing_muslim_remark(
            'صَلَّيْتُ مَعَ رَسُولِ اللَّهِ ﷺ بِمِنًى رَكْعَتَيْنِ فِي حَجَّةِ الْوَدَاعِ. '
            '(قَالَ مُسْلِم): حَارِثَةُ بْنُ وَهْبٍ الْخُزَاعِيُّ، هو أخو عبيد اللَّهِ بْنِ عُمَرَ لِأُمِّهِ.'
        )
        self.assertNotIn("قَالَ مُسْلِم", b2)
        self.assertIn("حَارِثَةُ", r2)

        # Inline isnad gloss MUST NOT be cut off before Matn
        inline_gloss = (
            'حَدَّثَنَا عَبْدُ الْحَمِيدِ. حَدَّثَنَا أَبُو إِسْحَاقَ. '
            '(قَالَ مُسْلِمٌ: أَبُو إِسْحَاقَ هُوَ إِبْرَاهِيمُ بْنُ مُحَمَّدِ بْنِ الْحَارِثِ) '
            'عَنْ عَطَاءِ بْنِ يَزِيدَ عَنْ أَبِي هُرَيْرَةَ قَالَ: قَالَ رَسُولُ اللَّهِ ﷺ "مَنْ سَبَّحَ اللَّهَ..."'
        )
        b3, r3 = _separate_trailing_muslim_remark(inline_gloss)
        self.assertEqual(r3, "")
        self.assertEqual(b3, inline_gloss)

        # Narrator Muslim al-Qurri ('قال شعبة: قال مسلم:') MUST stay intact in Matn
        qurri = 'فَأَمَّا عَبْدُ الرَّحْمَنِ فَفِي حَدِيثِهِ الْمُتْعَةُ. وأما ابن جعفر فقال: قال شُعْبَةُ: قَالَ مُسْلِمٌ: لَا أَدْرِي.'
        b4, r4 = _separate_trailing_muslim_remark(qurri)
        self.assertEqual(r4, "")
        self.assertIn("قَالَ مُسْلِمٌ", b4)

        # 2. Hybrid isnad stripper: Tahwil + Zuhri verb stripping + leading Taraddi + Ali b. Abi Talib + non-truncated 'بمثله'
        sah_a, matn_a, _ = _extract_muslim_sahabi_and_matn(
            'حَدَّثَنَا يَحْيَى. ح وحَدَّثَنِي حَرْمَلَةُ (وَاللَّفْظُ لَهُ) أَخْبَرَنَا ابْنُ وَهْبٍ عَنْ يُونُسَ، '
            'عَنِ ابْنِ شِهَابٍ عَنْ سَعِيدِ بْنِ الْمُسَيِّبِ؛ أَنَّ أَبَا هُرَيْرَةَ أَخْبَرَهُ؛ '
            'أَنَّ رَسُولَ اللَّهِ ﷺ قَالَ: "أُمِرْتُ أَنْ أُقَاتِلَ النَّاسَ".'
        )
        self.assertEqual(sah_a, "أَبَا هُرَيْرَةَ")
        self.assertTrue(matn_a.startswith("أَنَّ رَسُولَ اللَّهِ ﷺ"))

        sah_b, matn_b, _ = _extract_muslim_sahabi_and_matn(
            'حَدَّثَنَا ابْنُ نُمَيْرٍ عَنْ عُبَيْدِ الله عن نافع، عن ابن عمر؛ ﵄ قَالَ: كَانَ لِرَسُولِ اللَّهِ ﷺ مؤذنان.'
        )
        self.assertEqual(sah_b, "ابن عمر")
        self.assertFalse(matn_b.startswith("﵄"))
        self.assertTrue(matn_b.startswith("قَالَ:"))

        sah_c, matn_c, _ = _extract_muslim_sahabi_and_matn(
            'حَدَّثَنَا أَبُو كُرَيْبٍ. حَدَّثَنَا أَبُو أُسَامَةَ عَنْ إِبْرَاهِيمَ عَنْ أَبِيهِ؛ '
            'أَنَّهُ سَمِعَ عَلِيَّ بْنَ أَبِي طَالِبٍ يَقُولُ: نَهَانِي رَسُولُ اللَّهِ ﷺ عَنْ قِرَاءَةِ الْقُرْآنِ وَأَنَا رَاكِعٌ.'
        )
        self.assertEqual(sah_c, "عَلِيَّ بْنَ أَبِي طَالِبٍ")
        self.assertIn("نَهَانِي رَسُولُ اللَّهِ ﷺ", matn_c)

        # Narrative 'بمثله' inside Matn (#1592) MUST NOT be chopped by CHAIN_POINTER_ZIYADAH_UNVOC_RE
        sah_d, matn_d, _ = _extract_muslim_sahabi_and_matn(
            'حَدَّثَنَا هَارُونُ عَنْ مَعْمَرِ بْنِ عَبْدِ اللَّهِ؛\n'
            'أَنَّهُ أَرْسَلَ غُلَامَهُ بِصَاعِ قَمْحٍ. فَقَالَ: الطَّعَامُ بِالطَّعَامِ مِثْلًا بِمِثْلٍ. '
            'قِيلَ لَهُ: فَإِنَّهُ لَيْسَ بمثله. قال: إني أخاف أن يضارع.'
        )
        self.assertEqual(sah_d, "مَعْمَرِ بْنِ عَبْدِ اللَّهِ")
        self.assertIn("بِصَاعِ قَمْحٍ", matn_d)

        # 3. Pure ref-only detector vs genuine Ziyadah preservation
        self.assertTrue(_is_pure_ref_only_matn("بإسناد عقيل، عن الزهري، مثله.", "حدثنا حرملة بإسناد عقيل مثله."))
        self.assertTrue(_is_pure_ref_only_matn("عن النبي ﷺ، بنحو هذا.", "حدثنا محمد عن أبي هريرة عن النبي ﷺ، بنحو هذا."))
        self.assertTrue(_is_pure_ref_only_matn("أن رسول الله ﷺ قال:", "حدثنا أبو الطاهر عن أبي هريرة أن رسول الله ﷺ قال:"))
        self.assertTrue(_is_pure_ref_only_matn("يهذا الإسناد، نحوه.", "حدثنا إسحاق عن معمر يهذا الإسناد نحوه."))
        self.assertFalse(_is_pure_ref_only_matn('وَزَادَ: "تَمَامَ الْمِائَةِ".', 'حدثنا قتيبة بهذا الإسناد وزاد: "تمام المائة".'))
        self.assertFalse(_is_pure_ref_only_matn("وَلَيْسَ فِي حَدِيثِهِمْ غسل الرجلين.", "حدثنا أبو كريب في هذا الإسناد وليس في حديثهم غسل الرجلين."))

        # 4. Sahabi cleaning (OCR taraddi typo + Prophet rejection)
        self.assertEqual(_clean_sahabi("أَبِي هريرة رضي الله نه"), "أَبِي هريرة")
        self.assertEqual(_clean_sahabi("رسول الله مر على صبرة"), "")
        self.assertEqual(_clean_sahabi("الذي أنزلت عليه سورة البقرة"), "")

        # 5. Qudsi precision
        def _is_qudsi(txt: str) -> bool:
            no_q = QURAN_PLACEHOLDER_RE.sub(" __QURAN__ ", txt)
            u = strip_diacritics(expand_islamic_ligatures(no_q)).translate(ARABIC_CHAR_MAP)
            return bool(QUDSI_UNVOC_RE.search(u))

        self.assertTrue(_is_qudsi('قَالَ رَسُولُ اللَّهِ ﷺ: "قَالَ اللَّهُ ﷿: كُلُّ عَمَلِ ابْنِ آدَمَ لَهُ إِلَّا الصِّيَامَ"'))
        self.assertFalse(_is_qudsi('اللتان قال الله ﷿ لهما: ﴿إِنْ تَتُوبَا إِلَى اللَّهِ﴾'))
        self.assertFalse(_is_qudsi('فبذلك قال الله ﷿: وعلى الثلاثة الذين خلفوا.'))
        self.assertFalse(_is_qudsi('فقال الله تعالى لنبيه ﷺ: ولا تجهر بصلاتك فيسمع المشركون.'))

    def test_muslim_1727_staged_output_certified(self) -> None:
        import json
        import re
        from pathlib import Path
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_1727_muslim import MuslimParser

        staged = Path("data/staged/02_1727_muslim.jsonl")
        dropped_path = Path("data/staged/02_1727_muslim_dropped.jsonl")
        self.assertTrue(staged.exists(), "Run book_gate_runner --book 1727 first")
        self.assertTrue(dropped_path.exists(), "Expected Muslim dropped file (empty)")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped = [json.loads(line) for line in dropped_path.read_text(encoding="utf-8").splitlines() if line.strip()]

        self.assertGreaterEqual(len(rows), 6500)
        self.assertEqual(len(dropped), 0, "Sahih Muslim must have 0 dropped consensus-weak items")

        by_num = {r["hadith_num"]: r for r in rows}

        # Exact 1..3,033 Abd al-Baqi root accountability (excluding ONLY the 9 numbers absent from the 1955 printed edition)
        accounted: set[int] = set()

        def _mark_root(h: str) -> None:
            m = re.match(r"^(\d+)(?:-(\d+))?", str(h))
            if m:
                n1 = int(m.group(1))
                accounted.add(n1)
                if m.group(2):
                    for k in range(n1, int(m.group(2)) + 1):
                        accounted.add(k)

        for r in rows:
            _mark_root(r["hadith_num"])
            for tk in r.get("internal_takhrij") or []:
                _mark_root(tk.get("hadith_num", ""))

        known_absent_1955 = {937, 961, 1065, 1076, 1173, 1367, 1824, 2183, 2202}
        unexpected_missing = [n for n in range(1, 3034) if n not in accounted and n not in known_absent_1955]
        self.assertEqual(unexpected_missing, [], f"Missing Sahih Muslim root numbers: {unexpected_missing}")

        # All 13 verified root-number OCR repairs accounted for
        for rn in (299, 822, 1066, 1068, 1683, 1869, 2309, 2483, 2495, 2575, 2620, 2780):
            self.assertIn(rn, accounted, f"OCR-repaired root #{rn} missing")

        # Muqaddimah roots #1..#7 preserved with 'مسلم (المقدمة)' + clean #5 (folded secondary chain)
        for hn in ("1", "2", "3", "4", "5", "6", "7"):
            self.assertIn(hn, by_num, f"Muqaddimah root #{hn} missing")
            self.assertEqual(by_num[hn]["grade_authenticated_by"], "مسلم (المقدمة)")
        self.assertGreaterEqual(len(by_num["5"]["internal_takhrij"]), 1)
        self.assertNotIn("حدثنا علي بن حفص", by_num["5"]["matn_clean"])

        # Main opening #8 (Jibril hadith), Golden #360 (camel meat) & #597 (Tasbih + تمام المائة),
        # Jabir long hadith #3006..#3014, final #3033
        for hn in ("8", "360", "597", "3006", "3007", "3014", "3033"):
            self.assertIn(hn, by_num, f"Golden Muslim hadith #{hn} missing")
            self.assertEqual(by_num[hn]["grade_tier"], "sahih")
        self.assertGreaterEqual(len(by_num["360"]["internal_takhrij"]), 1)
        self.assertGreaterEqual(len(by_num["597"]["internal_takhrij"]), 1)
        self.assertIn("المايه", by_num["597"]["matn_clean"])

        # Key repaired edge cases: #102, #188, #480/2, #711, #1092/3, #1111, #1592, #1731, #1751, #2136, #2381
        self.assertIn("صبره طعام", by_num["102"]["matn_clean"])
        self.assertIn("ادني اهل الجنه", by_num["188"]["matn_clean"])
        self.assertIn("علي", normalize_ar(by_num["480/2"]["sahabi_name"]))
        self.assertNotIn("ابو الحسين", by_num["711"]["matn_clean"])
        self.assertIn("خطا", normalize_ar(by_num["711"]["grade_note_ar"]))
        self.assertFalse(by_num["1092/3"]["matn_original"].startswith("﵄"))
        self.assertNotIn("رضي الله", normalize_ar(by_num["1111"]["sahabi_name"]))
        self.assertIn("بصاع قمح", by_num["1592"]["matn_clean"])
        self.assertGreaterEqual(len(by_num["1731"]["internal_takhrij"]), 2)
        self.assertGreaterEqual(len(by_num["1751"]["internal_takhrij"]), 2)
        self.assertIn("سمره", normalize_ar(by_num["2136"]["sahabi_name"]))
        self.assertIn("انس", normalize_ar(by_num["2381"]["sahabi_name"]))

        # Mu'allaqat & Qudsi precision
        for hn in ("369", "599", "2288"):
            self.assertEqual(by_num[hn]["narration_type"], "muallaq", f"Expected muallaq on #{hn}")
        for hn in ("128", "2675", "2824", "2985"):
            self.assertEqual(by_num[hn]["narration_type"], "qudsi", f"Expected qudsi on #{hn}")
        for hn in ("446", "1479/5", "2769", "2905/6"):
            if hn in by_num:
                self.assertNotEqual(by_num[hn]["narration_type"], "qudsi", f"False qudsi on #{hn}")

        # Global cleanliness invariants across ALL 6,531 staged Sahih Muslim rows
        for r in rows:
            mo = r["matn_original"]
            mc = r["matn_clean"]
            sn = normalize_ar(r["sahabi_name"])
            self.assertEqual(r["grade_tier"], "sahih")
            self.assertGreaterEqual(len(normalize_ar(mo).split()), 2, f"Empty matn in #{r['hadith_num']}")
            if r["narration_type"] != "muallaq":
                self.assertTrue(r["sahabi_name"].strip(), f"Empty sahabi in #{r['hadith_num']}")
            self.assertNotIn("<hr", mo.lower())
            self.assertNotIn("<span", mo.lower())
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("⦗", mo)
            self.assertNotIn("_________", mo)
            self.assertNotIn("النووي", mc, f"Nawawi commentary leak in #{r['hadith_num']}")
            self.assertNotIn("الازهري", mc, f"Azhari commentary leak in #{r['hadith_num']}")
            self.assertNotIn("قال ابو اسحاق", mc, f"Abu Ishaq remark leak in #{r['hadith_num']}")
            self.assertNotIn("قال ابو الحسين مسلم", mc, f"Imam Muslim remark leak in #{r['hadith_num']}")
            self.assertIsNone(ISNAD_LEAK_RE.search(mc[:80]), f"Isnad leak in #{r['hadith_num']}: {mc[:80]}")
            self.assertIsNone(re.match(r"^[\uFD40-\uFD4F]", mo), f"Leading taraddi in #{r['hadith_num']}")
            self.assertNotIn("رضي الله", sn, f"Taraddi leaked in sahabi #{r['hadith_num']}")
            self.assertNotIn("رسول الله", sn, f"Prophet leaked in sahabi #{r['hadith_num']}")
            self.assertNotIn("النبي", sn, f"Prophet leaked in sahabi #{r['hadith_num']}")

        self.assertEqual(MuslimParser.book_id, 1727)

    def test_darimi_21795_parser_helpers_and_rules(self) -> None:
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_21795_darimi import (
            _classify_darimi_narration_type,
            _extract_darimi_speaker_and_matn,
            _strip_darimi_trailing_remark,
            classify_darimi_verdict,
        )

        # 1. Husayn Salim Asad verdict taxonomy: pure authentic / OCR typo repair / weak-isnad rescues
        for v_txt, expected_tier in (
            ("إسناده صحيح", "sahih"),
            ("إسناده جيد", "sahih"),
            ("إسناده قوي", "sahih"),
            ("رجاله ثقات", "sahih"),
            ("أسانيدها جيدة", "sahih"),
            ("الإسناده صحيح", "sahih"),
            ("إسناده حسن", "hasan"),
            ("إسناده ضعيف ولكن الحديث صحيح", "sahih"),
            ("في إسناده ابن إسحاق مدلس وقد عنعن والحديث متفق عليه", "sahih"),
            ("إسناده ضعيف ولكنه يتقوى بشواهده", "hasan"),
            ("إسناده ضعيف لجهالة ... وإلى أبي البداح إسناده صحيح", "sahih"),
            ("إسناده ضعيف ولكن هذا إسناد صحيح", "sahih"),
            ("لم يحكم عليه المحقق", "unknown"),
            ("", "unknown"),
        ):
            tier, _, _, _, drop_reason = classify_darimi_verdict(v_txt)
            self.assertEqual(tier, expected_tier, f"Verdict misclassified: {v_txt!r} -> {tier}")
            self.assertEqual(drop_reason, "", f"Unexpected drop_reason for {v_txt!r}")

        # 2. Mukhtalaf preservation with authenticator + 1..3 weakeners
        for v_txt in (
            "إسناده رجاله ثقات غير أن ابن إسحاق قد عنعن ومع ذلك فقد قال الحافظ في الفتح إسناده حسن (قلت: وكذا قال الأرناؤوطان)",
            "رجاله ثقات لكن ابن أبي حاتم",
            "رجاله ثقات غير أن سماع الحسن من سمرة لم يقطع به والله أعلم",
            "إسناده فيه أم عاصم وما رأيت فيها جرحا ولا تعديلا فهي على شرط ابن حبان",
        ):
            tier, auth, weak, _, drop_reason = classify_darimi_verdict(v_txt)
            self.assertEqual(tier, "mukhtalaf", f"Expected mukhtalaf for: {v_txt!r}")
            self.assertTrue(auth.strip())
            self.assertGreaterEqual(len(weak), 1)
            self.assertLessEqual(len(weak), 3)
            self.assertEqual(drop_reason, "")

        # 3. True consensus-weak quarantine (including #3333 editorial note + 'إسناده منقطع')
        for v_txt in (
            "إسناده ضعيف",
            "إسناده صحيح وهو مرسل",
            "إسناده صحيح غير أنه منقطع",
            "إسناده صحيح ولكنه شاذ",
            "هكذا سمعه أبو محمد فرواه كما سمعه ولكنه ذكر الرواية الصحيحة في آخر الأثر. إسناده منقطع عمر بن سليم لم يدرك ابن الخطاب",
        ):
            tier, _, _, _, drop_reason = classify_darimi_verdict(v_txt)
            self.assertEqual(tier, "daif_consensus", f"Expected daif_consensus for: {v_txt!r}")
            self.assertTrue(drop_reason)

        # 4. Single-line Darimi isnad stripping (no 'ح' eaten from 'حَدَّثَنَا', word-boundary on 'عَامِرٍ', #1003 fiqh topic, #2341 'وَرَفَعَهُ')
        sp, matn = _extract_darimi_speaker_and_matn(
            "حَدَّثَنَا سُفْيَانُ، عَنْ عَامِرٍ، قَالَ: «لَا بَأْسَ بِذَلِكَ فِي الصَّلَاةِ»"
        )
        self.assertIn("عَامِر", sp)
        self.assertNotIn("َدَّثَنَا", matn)
        self.assertIsNone(ISNAD_LEAK_RE.search(normalize_ar(matn)[:80]))

        sp_1003, matn_1003 = _extract_darimi_speaker_and_matn(
            "أَخْبَرَنَا مُحَمَّدُ بْنُ يُوسُفَ، حَدَّثَنَا سُفْيَانُ، عَنْ مُغِيرَةَ، عَنْ إِبْرَاهِيمَ، "
            "فِي الْمَرْأَةِ تُجْنِبُ، ثُمَّ تَحِيضُ، قَالَ: «تَغْتَسِلُ»"
        )
        self.assertEqual(sp_1003, "إِبْرَاهِيمَ")
        self.assertTrue(matn_1003.startswith("فِي الْمَرْأَةِ"))
        self.assertIsNone(ISNAD_LEAK_RE.search(normalize_ar(matn_1003)[:80]))

        sp_2341, _ = _extract_darimi_speaker_and_matn(
            "أَخْبَرَنَا عَفَّانُ، عَنْ شُعْبَةَ، عَنْ أَبِي سَعِيدٍ، وَرَفَعَهُ، أَنَّهُ قَالَ: فِي سَبَايَا أَوْطَاسٍ «لَا تُوطَأُ حَامِلٌ»"
        )
        self.assertEqual(sp_2341, "أَبِي سَعِيدٍ")

        # 5. Trailing Imam al-Darimi remark stripping (even on short 2-word matns like #950)
        before_950, rem_950 = _strip_darimi_trailing_remark("قَالَ: «بِالْأَقْرَاءِ»، قَالَ أَبُو مُحَمَّدٍ: وَهُوَ قَوْلِي")
        self.assertEqual(before_950, "قَالَ: «بِالْأَقْرَاءِ»")
        self.assertIn("أَبُو مُحَمَّدٍ", rem_950)

        # 6. Narration-type precision (Qudsi vs Quranic ayah guard, #169 Sahabi letter, Anas b. Sirin Maqtu, #2341 'ورفعه' Marfu)
        self.assertEqual(
            _classify_darimi_narration_type(
                raw_body="عَنِ النَّبِيِّ ﷺ قَالَ: قَالَ اللَّهُ ﵎: أَنَا عِنْدَ ظَنِّ عَبْدِي بِي",
                matn_orig="عَنِ النَّبِيِّ ﷺ قَالَ: قَالَ اللَّهُ ﵎: أَنَا عِنْدَ ظَنِّ عَبْدِي بِي",
                matn_norm=normalize_ar("عن النبي صلى الله عليه وسلم قال قال الله عز وجل انا عند ظن عبدي بي"),
                sahabi_name="وَاثِلَةَ بْنِ الْأَسْقَعِ",
                verdict_text="إسناده صحيح",
                verdict_type_hint="",
                is_no_isnad_qala=False,
            ),
            "qudsi",
        )
        self.assertEqual(
            _classify_darimi_narration_type(
                raw_body="عَنِ النَّبِيِّ ﷺ قَالَ: قَالَ اللَّهُ تَعَالَى: ﴿إِنَّ اللَّهَ اشْتَرَى مِنَ الْمُؤْمِنِينَ﴾",
                matn_orig="عَنِ النَّبِيِّ ﷺ قَالَ: قَالَ اللَّهُ تَعَالَى: ﴿إِنَّ اللَّهَ اشْتَرَى مِنَ الْمُؤْمِنِينَ﴾",
                matn_norm=normalize_ar("عن النبي صلى الله عليه وسلم قال قال الله تعالي ان الله اشتري من المؤمنين"),
                sahabi_name="أَبِي هُرَيْرَةَ",
                verdict_text="إسناده صحيح",
                verdict_type_hint="",
                is_no_isnad_qala=False,
            ),
            "marfu",
        )
        self.assertEqual(
            _classify_darimi_narration_type(
                raw_body="عَنْ عُمَرَ بْنِ الْخَطَّابِ كَتَبَ إِلَيْهِ: فَانْظُرْ سُنَّةَ رَسُولِ اللَّهِ ﷺ",
                matn_orig="كَتَبَ إِلَيْهِ: فَانْظُرْ سُنَّةَ رَسُولِ اللَّهِ ﷺ",
                matn_norm=normalize_ar("كتب اليه فانظر سنه رسول الله صلى الله عليه وسلم"),
                sahabi_name="عُمَرَ بْنَ الْخَطَّابِ",
                verdict_text="إسناده صحيح",
                verdict_type_hint="",
                is_no_isnad_qala=False,
            ),
            "mawquf",
        )
        self.assertEqual(
            _classify_darimi_narration_type(
                raw_body="عَنْ أَنَسِ بْنِ سِيرِينَ قَالَ: «لَا بَأْسَ بِهِ»",
                matn_orig="قَالَ: «لَا بَأْسَ بِهِ»",
                matn_norm=normalize_ar("قال لا باس به"),
                sahabi_name="أَنَسِ بْنِ سِيرِينَ",
                verdict_text="إسناده صحيح",
                verdict_type_hint="",
                is_no_isnad_qala=False,
            ),
            "maqtu",
        )
        self.assertEqual(
            _classify_darimi_narration_type(
                raw_body="عَنْ أَبِي سَعِيدٍ، وَرَفَعَهُ، أَنَّهُ قَالَ: «لَا تُوطَأُ حَامِلٌ»",
                matn_orig="أَنَّهُ قَالَ: «لَا تُوطَأُ حَامِلٌ»",
                matn_norm=normalize_ar("انه قال لا توطا حامل"),
                sahabi_name="أَبِي سَعِيدٍ",
                verdict_text="إسناده حسن",
                verdict_type_hint="",
                is_no_isnad_qala=False,
            ),
            "marfu",
        )

    def test_darimi_21795_staged_output_certified(self) -> None:
        import json
        import re
        from pathlib import Path
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_21795_darimi import DarimiParser

        staged = Path("data/staged/09_21795_darimi.jsonl")
        dropped_path = Path("data/staged/09_21795_darimi_dropped.jsonl")
        self.assertTrue(staged.exists(), "Run book_gate_runner --book 21795 first")
        self.assertTrue(dropped_path.exists(), "Expected Darimi dropped quarantine file")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped = [json.loads(line) for line in dropped_path.read_text(encoding="utf-8").splitlines() if line.strip()]

        self.assertGreaterEqual(len(rows), 2600)
        self.assertGreaterEqual(len(dropped), 650)

        by_num = {r["hadith_num"]: r for r in rows}
        dropped_by_num = {r["hadith_num"]: r for r in dropped}

        # Exact numbering accountability across 1..3,546 minus the 9 genuine Dar al-Mughni print gaps
        known_print_gaps = {589, 667, 688, 959, 1696, 1707, 1868, 2088, 2149}
        accounted: set[int] = set()
        for r in rows + dropped:
            m = re.match(r"^(\d+)", str(r["hadith_num"]))
            if m:
                accounted.add(int(m.group(1)))
            for tk in r.get("internal_takhrij") or []:
                m2 = re.match(r"^(\d+)", str(tk.get("hadith_num", "")))
                if m2:
                    accounted.add(int(m2.group(1)))
        missing = [n for n in range(1, 3547) if n not in accounted and n not in known_print_gaps]
        self.assertEqual(missing, [], f"Missing Sunan al-Darimi hadith numbers: {missing[:15]}")

        # Key spot checks: opening #1, Sahabi letter #169, OCR typo repair #699, unnumbered recovery #954,
        # #1003 fiqh split, sub-hadiths #1181/2/#1299/2/#1658/2, Marfu elevation #2341, mukhtalaf #2833,
        # shared-matn fold #3190, final #3546
        self.assertEqual(by_num["1"]["grade_tier"], "sahih")
        self.assertEqual(by_num["1"]["narration_type"], "marfu")
        self.assertEqual(by_num["169"]["narration_type"], "mawquf")
        self.assertEqual(by_num["699"]["grade_tier"], "sahih")
        self.assertEqual(by_num["699"]["narration_type"], "marfu")
        self.assertEqual(by_num["954"]["grade_tier"], "sahih")
        self.assertEqual(by_num["954"]["narration_type"], "maqtu")
        self.assertEqual(by_num["1003"]["sahabi_name"], "إِبْرَاهِيمَ")
        for sub_hn in ("1181/2", "1299/2", "1658/2"):
            self.assertIn(sub_hn, by_num, f"Missing unnumbered sub-hadith #{sub_hn}")
            self.assertEqual(by_num[sub_hn]["narration_type"], "marfu")
            self.assertEqual(by_num[sub_hn]["grade_tier"], "sahih")
        self.assertEqual(by_num["2341"]["narration_type"], "marfu")
        self.assertEqual(by_num["2341"]["sahabi_name"], "أَبِي سَعِيدٍ")
        self.assertEqual(by_num["2833"]["grade_tier"], "mukhtalaf")
        self.assertEqual(by_num["2833"]["narration_type"], "marfu")
        self.assertGreaterEqual(len(by_num["3190"]["internal_takhrij"]), 2)
        self.assertEqual(by_num["3546"]["grade_tier"], "sahih")

        # Rescued weak-isnad / authentic-matn entries (#1938, #2154) MUST NOT be dropped
        folded_in_staged: set[str] = {
            str(tk.get("hadith_num", ""))
            for r in rows
            for tk in (r.get("internal_takhrij") or [])
        }
        for hn in ("1938", "2154"):
            self.assertNotIn(hn, dropped_by_num, f"False drop on rescued #{hn}")
            self.assertTrue(hn in by_num or hn in folded_in_staged)

        # Qudsi precision: 7 authentic Qudsi preserved; #47 is NOT false Qudsi
        for qhn in ("1395", "1492", "1811", "2773", "2828", "2830", "2870"):
            self.assertEqual(by_num[qhn]["narration_type"], "qudsi", f"Expected qudsi on #{qhn}")
        if "47" in by_num:
            self.assertNotEqual(by_num["47"]["narration_type"], "qudsi")

        # True consensus-weak quarantined cleanly (#5 mursal, #73 mudallis, #854 shadh, #3333 munqati')
        for hn in ("5", "73", "854", "3333"):
            self.assertIn(hn, dropped_by_num, f"Expected #{hn} in dropped quarantine")
            self.assertEqual(dropped_by_num[hn]["grade_tier"], "daif_consensus")

        # Global cleanliness invariants across ALL staged Darimi rows
        for r in rows:
            mo = r["matn_original"]
            self.assertNotEqual(r["grade_tier"], "daif_consensus")
            self.assertGreaterEqual(len(normalize_ar(mo).split()), 2, f"Empty matn in #{r['hadith_num']}")
            self.assertNotIn("<span", mo)
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("⦗", mo)
            self.assertNotIn("⦘", mo)
            self.assertNotIn("[تعليق المحقق]", mo)
            self.assertIsNone(ISNAD_LEAK_RE.search(r["matn_clean"][:80]), f"Isnad leak in #{r['hadith_num']}")
            if r["narration_type"] in ("marfu", "qudsi", "mawquf"):
                self.assertTrue(r["sahabi_name"].strip(), f"Empty sahabi_name on musnad #{r['hadith_num']}")
            if r["sahabi_name"] != "أبو محمد الدارمي":
                self.assertNotIn("قال ابو محمد", r["matn_clean"], f"Residual al-Darimi remark in #{r['hadith_num']}")
            if r["grade_tier"] == "mukhtalaf":
                self.assertTrue(r["grade_authenticated_by"].strip())
                self.assertGreaterEqual(len(r["grade_weakened_list"]), 1)
                self.assertLessEqual(len(r["grade_weakened_list"]), 3)

        self.assertEqual(DarimiParser.book_id, 21795)

    def test_malik_1699_parser_helpers_and_rules(self) -> None:
        from scripts.pipeline.common_arabic import ARABIC_CHAR_MAP, strip_diacritics
        from scripts.pipeline.parsers.p_1699_malik import (
            MALIK_ISNAD_OPENER_RE,
            PURE_MALIK_FIQH_RE,
            _clean_muwatta_noise,
            _has_prophetic_matn,
            _is_qudsi_matn,
            _resolve_relative_speaker,
            _unwrap_page_events,
        )

        # 1. Swallowed title span unwrapping (rescuing 7 spans where </span> closed mid-sentence after \n\n)
        raw_swallowed = (
            '<span data-type="title">بَابُ مَا جَاءَ فِيمَنْ رَعَفَ\n\n'
            '١٢ - حَدَّثَنِي يَحْيَى، عَنْ مَالِكٍ</span> عَنْ نَافِعٍ، عَنِ ابْنِ عُمَرَ'
        )
        ev = _unwrap_page_events(raw_swallowed)
        self.assertEqual(len(ev), 2)
        self.assertEqual(ev[0][0], "title2")
        self.assertIn("رَعَفَ", ev[0][1])
        self.assertEqual(ev[1][0], "text")
        self.assertIn("١٢ - حَدَّثَنِي", ev[1][1])
        self.assertIn("عَنْ نَافِعٍ", ev[1][1])

        # 2. 'قال مالك عن/بلغني' is an ISNAD opener (NOT pure Malik fiqh!), while 'قال مالك: الأمر عندنا' IS fiqh
        for isnad_op in (
            "قَالَ مَالِكٌ، عَنْ نَافِعٍ، عَنْ عَبْدِ اللَّهِ بْنِ عُمَرَ",
            "قَالَ يَحْيَى: قَالَ مَالِكٌ، عَنْ جَعْفَرِ بْنِ مُحَمَّدٍ",
            "قَالَ مَالِكٌ: وَبَلَغَنِي عَنْ سَعِيدٍ",
        ):
            u = strip_diacritics(isnad_op).translate(ARABIC_CHAR_MAP)
            self.assertTrue(MALIK_ISNAD_OPENER_RE.match(u), f"Expected isnad opener: {isnad_op}")
        for fiqh_op in (
            "قَالَ مَالِكٌ: الْأَمْرُ الْمُجْتَمَعُ عَلَيْهِ عِنْدَنَا",
            "سُئِلَ مَالِكٌ عَنِ الرَّجُلِ يَنَامُ",
            "حَدَّثَنِي يَحْيَى، قَالَ مَالِكٌ: لَا يَجُوزُ",
        ):
            u = strip_diacritics(fiqh_op).translate(ARABIC_CHAR_MAP)
            self.assertFalse(MALIK_ISNAD_OPENER_RE.match(u))
            self.assertTrue(PURE_MALIK_FIQH_RE.match(u), f"Expected pure Malik fiqh: {fiqh_op}")

        # 3. Prophetic detection ignores honorific appositives ('زوج النبي ﷺ') & Prophet Ibrahim ﷺ (p2385)
        self.assertFalse(_has_prophetic_matn("عَنْ عَائِشَةَ زَوْجِ النَّبِيِّ ﷺ أَنَّهَا كَانَتْ تَقُولُ"))
        self.assertFalse(_has_prophetic_matn("قَالَ إِبْرَاهِيمُ ﷺ: يَا رَبِّ مَا هَذَا؟ قَالَ: وَقَارٌ يَا إِبْرَاهِيمُ"))
        self.assertTrue(_has_prophetic_matn("أَنَّ رَسُولَ اللَّهِ ﷺ قَالَ: نَهَى عَنِ النَّجْشِ"))

        # 4. Qudsi precision: genuine Qudsi vs Quranic ﴿...﴾ citations & Ibrahim p2385
        self.assertTrue(_is_qudsi_matn('قَالَ رَسُولُ اللَّهِ ﷺ: قَالَ اللَّهُ ﵎: «إِذَا أَحَبَّ عَبْدِي لِقَائِي أَحْبَبْتُ لِقَاءَهُ»'))
        self.assertFalse(_is_qudsi_matn('قَالَ اللَّهُ تَعَالَى: ﴿إِنَّ اللَّهَ يَأْمُرُ بِالْعَدْلِ﴾'))
        self.assertFalse(_is_qudsi_matn('قَالَ إِبْرَاهِيمُ ﷺ... وَقَارٌ يَا إِبْرَاهِيمُ'))

        # 5. Family-chain relative resolution
        self.assertEqual(_resolve_relative_speaker("عن سالم بن عبد الله", "أَبِيهِ"), "عبد الله بن عمر")
        self.assertEqual(_resolve_relative_speaker("عن جعفر بن محمد", "أَبِيهِ"), "محمد بن علي الباقر")
        self.assertEqual(_resolve_relative_speaker("عن ابن بجيد الانصاري", "جَدَّتِهِ"), "أم بجيد الأنصارية")
        self.assertEqual(_resolve_relative_speaker("ان ابا البداح بن عاصم بن عدي", "أَبِيهِ"), "عاصم بن عدي")

        # 6. Noise cleaning (Vol 1 index brackets, Shamela #...@348, repeated quotes)
        cleaned = _clean_muwatta_noise('فَيَطُوفُ #وَيَسْعَى@٣٤٨ """""" ⦗٤٢٧⦘[٤٢٨]⦗٤٢٩⦘[٤٤٢]-')
        self.assertEqual(cleaned, "فَيَطُوفُ وَيَسْعَى")

    def test_malik_1699_staged_output_certified(self) -> None:
        import json
        import re
        from pathlib import Path
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_1699_malik import MalikParser, _is_unresolved_relative

        staged = Path("data/staged/07_1699_malik.jsonl")
        dropped_path = Path("data/staged/07_1699_malik_dropped.jsonl")
        self.assertTrue(staged.exists(), "Run book_gate_runner --book 1699 first")
        self.assertTrue(dropped_path.exists(), "Expected Muwatta Malik dropped file (empty)")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped = [json.loads(line) for line in dropped_path.read_text(encoding="utf-8").splitlines() if line.strip()]

        self.assertGreaterEqual(len(rows), 1950)
        self.assertEqual(len(dropped), 0, "Muwatta Malik has zero consensus-weak dropped entries")

        by_num = {r["hadith_num"]: r for r in rows}

        # Exact 1,826 / 1,826 unique (Kitab, Num>=1) accountability across all 61 Kutub
        accounted_pairs: set[tuple[int, int]] = set()
        for r in rows:
            m = re.match(r"^(\d+)/(\d+)$", str(r["hadith_num"]))
            if m and int(m.group(2)) >= 1:
                accounted_pairs.add((int(m.group(1)), int(m.group(2))))
            for tk in r.get("internal_takhrij") or []:
                m2 = re.match(r"^(\d+)/(\d+)$", str(tk.get("hadith_num", "")))
                if m2 and int(m2.group(2)) >= 1:
                    accounted_pairs.add((int(m2.group(1)), int(m2.group(2))))
        self.assertEqual(len(accounted_pairs), 1826, "Expected 100% unique (Kitab, Num) accountability across 61 Kutub")
        self.assertEqual({k for k, _ in accounted_pairs}, set(range(1, 62)))

        # Golden spot checks (marfu, qudsi, muallaq balagh/mursal, mawquf, maqtu)
        self.assertEqual(by_num["1/1"]["narration_type"], "marfu")
        self.assertEqual(by_num["1/1"]["grade_tier"], "sahih")
        self.assertEqual(by_num["1/2"]["narration_type"], "marfu")
        self.assertIn("عَائِشَة", by_num["1/2"]["sahabi_name"])
        self.assertEqual(by_num["1/3"]["narration_type"], "muallaq")
        self.assertEqual(by_num["1/3"]["grade_tier"], "unknown")
        self.assertEqual(by_num["2/12"]["narration_type"], "marfu")
        self.assertIn("هُرَيْرَة", by_num["2/12"]["sahabi_name"])
        self.assertEqual(by_num["2/41"]["narration_type"], "marfu")
        self.assertIn("الْمُغِيرَة", by_num["2/41"]["sahabi_name"])
        self.assertEqual(by_num["2/64"]["narration_type"], "mawquf")
        self.assertIn("عمر", normalize_ar(by_num["2/64"]["sahabi_name"]))
        self.assertEqual(by_num["6/7 (م)"]["narration_type"], "mawquf")
        self.assertEqual(by_num["20/171"]["narration_type"], "mawquf")
        self.assertEqual(by_num["20/218"]["narration_type"], "marfu")
        self.assertIn("عاصم", by_num["20/218"]["sahabi_name"])
        self.assertEqual(by_num["22/6"]["narration_type"], "muallaq")
        self.assertEqual(by_num["28/41"]["narration_type"], "marfu")
        self.assertIn("عَلِيّ", by_num["28/41"]["sahabi_name"])
        self.assertEqual(by_num["31/97"]["narration_type"], "marfu")
        self.assertEqual(by_num["36/5"]["narration_type"], "muallaq")
        self.assertEqual(by_num["36/5"]["grade_tier"], "unknown")
        self.assertEqual(by_num["47/8"]["narration_type"], "muallaq")
        self.assertEqual(by_num["47/8"]["grade_tier"], "unknown")
        self.assertEqual(by_num["49/8"]["narration_type"], "marfu")
        self.assertIn("أم بجيد", by_num["49/8"]["sahabi_name"])
        self.assertEqual(by_num["58/4"]["narration_type"], "marfu")
        self.assertIn("أم بجيد", by_num["58/4"]["sahabi_name"])
        self.assertEqual(by_num["61/1"]["narration_type"], "muallaq")
        self.assertEqual(by_num["61/1"]["grade_tier"], "unknown")

        # Exact 7 authentic Qudsi hadiths & zero false Qudsis (58/2 Quranic citation)
        qudsi_nums = {r["hadith_num"] for r in rows if r["narration_type"] == "qudsi"}
        self.assertEqual(qudsi_nums, {"3/39", "13/4", "15/30", "16/50", "18/58", "51/13", "51/16"})
        self.assertNotEqual(by_num["58/2"]["narration_type"], "qudsi")

        # Global cleanliness invariants across ALL staged Muwatta Malik rows
        for r in rows:
            mo = r["matn_original"]
            self.assertNotEqual(r["grade_tier"], "daif_consensus")
            self.assertGreaterEqual(len(normalize_ar(mo).split()), 2, f"Empty matn in #{r['hadith_num']}")
            self.assertNotIn("<span", mo)
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("⦗", mo)
            self.assertNotIn("⦘", mo)
            self.assertNotIn('""', mo)
            self.assertIsNone(re.search(r"#\S+@\S+", mo), f"Shamela glitch in #{r['hadith_num']}")
            self.assertIsNone(re.search(r"\[[٠-٩0-9]{2,4}\]", mo), f"Bracket page marker in #{r['hadith_num']}")
            self.assertIsNone(ISNAD_LEAK_RE.search(r["matn_clean"][:80]), f"Isnad leak in #{r['hadith_num']}")
            self.assertFalse(
                _is_unresolved_relative(r["sahabi_name"]),
                f"Unresolved relative speaker in #{r['hadith_num']}: {r['sahabi_name']!r}",
            )
            if r["narration_type"] in ("marfu", "qudsi"):
                self.assertEqual(r["grade_tier"], "sahih", f"Connected {r['narration_type']} must be sahih: #{r['hadith_num']}")
                self.assertTrue(r["sahabi_name"].strip(), f"Empty sahabi in #{r['hadith_num']}")
            elif r["narration_type"] == "muallaq":
                self.assertEqual(r["grade_tier"], "unknown", f"Muallaq must inherit in Stage B: #{r['hadith_num']}")
                self.assertTrue(r["sahabi_name"].strip(), f"Empty speaker in muallaq #{r['hadith_num']}")
            if r["narration_type"] != "maqtu":
                mc = normalize_ar(mo)
                self.assertIsNone(
                    re.search(r"(?<!بن )(?<!ابن )\b(?:قال|سيل)\s+مالك\b", mc),
                    f"Residual Malik commentary inside non-maqtu matn #{r['hadith_num']}",
                )

        self.assertEqual(MalikParser.book_id, 1699)

    def test_majma_61_parser_helpers_and_rules(self) -> None:
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_61_majma_zawaid import (
            _match_hadith_start,
            _split_inline_hadith_line,
            _unwrap_inline_spans,
            classify_haythami_verdict,
            classify_majma_narration_type,
            detect_is_ahmad_only,
            extract_majma_sahabi_and_matn,
            split_matn_and_haythami_tail,
        )

        # 1. Inline auto-TOC <span> unwrapping WITHOUT inserting spaces
        self.assertEqual(
            _unwrap_inline_spans('الْ<span data-type="title" id=toc-1>بَابَ</span>'),
            "الْبَابَ",
        )
        self.assertEqual(
            _unwrap_inline_spans('<span data-type="title" id=toc-2>بِأَبِ</span>ي أَنْتَ'),
            "بِأَبِي أَنْتَ",
        )

        # 2. Inline mid-line hadith splitting & Badr/Uhud sub-list protection
        parts = _split_inline_hadith_line(
            "٤ - ٢٦٤ - بَابُ الْكُسُوفِ ٣٢٦١ عَنْ أَبِي شُرَيْحٍ قَالَ: كَسَفَتِ الشَّمْسُ",
            3260,
        )
        self.assertEqual(len(parts), 2)
        self.assertTrue(parts[1].startswith("٣٢٦١"))
        self.assertEqual(_match_hadith_start(parts[1], 3260)[0], 3261)
        self.assertEqual(_match_hadith_start("١١٣٨٢ وَعَنِ ابْنِ عَبَّاسٍ قَالَ:", 11381)[0], 11382)
        # Badr/Uhud sub-roster numbers (1..235 inside #10040) MUST NOT split as new hadiths!
        self.assertIsNone(_match_hadith_start("١ - أَبُو بَكْرٍ الصِّدِّيقُ", 10040))

        # 3. Haythami tail separation (pre-rawahu editorial 'قلت:', Sahabi dialogue guard, wrapped 'وفيه', mid-line ms[0], '(*)' strip)
        matn_s, tail_s, q_s = split_matn_and_haythami_tail(
            [
                "وَعَنْ أَبِي ذَرٍّ قَالَ: «أَتَيْتُ النَّبِيَّ ﷺ».",
                'قُلْتُ: يَا رَسُولَ اللَّهِ، الصَّلَاةُ؟ قَالَ: " خَيْرٌ مَوْضُوعٌ ".',
                "قُلْتُ: فِي الصَّحِيحِ طَرَفٌ مِنْهُ.",
                "رَوَاهُ أَحْمَدُ، وَرِجَالُهُ ثِقَاتٌ (*).",
            ]
        )
        self.assertIn("يَا رَسُولَ اللَّهِ", matn_s)
        self.assertNotIn("فِي الصَّحِيحِ", matn_s)
        self.assertNotIn("رَوَاهُ أَحْمَدُ", matn_s)
        self.assertNotIn("(*)", tail_s)
        self.assertIn("فِي الصَّحِيحِ", q_s)

        matn_1050, tail_1050, _ = split_matn_and_haythami_tail(
            [
                'وَلَهُ عِنْدَ أَبِي يَعْلَى: أَنَّ رَسُولَ اللَّهِ ﷺ قَالَ: " إِنَّ اللَّهَ وِتْرٌ ".',
                "وَفِيهِ",
                "أَحْمَدُ بْنُ عِمْرَانَ الْأَخْنَسِيُّ، مَتْرُوكٌ.",
            ]
        )
        self.assertNotIn("مَتْرُوكٌ", matn_1050)
        self.assertIn("مَتْرُوكٌ", tail_1050)

        # 4. detect_is_ahmad_only precision (positive, multi-source negative, critic-Ahmad negative, cross-ref guard)
        self.assertTrue(detect_is_ahmad_only("رَوَاهُ أَحْمَدُ، وَرِجَالُهُ رِجَالُ الصَّحِيحِ."))
        self.assertTrue(detect_is_ahmad_only("رَوَاهُ عَبْدُ اللَّهِ بْنُ أَحْمَدَ، وَرِجَالُهُ ثِقَاتٌ."))
        self.assertTrue(
            detect_is_ahmad_only(
                "رَوَاهُ أَحْمَدُ، وَرِجَالُهُ رِجَالُ الصَّحِيحِ. قُلْتُ: وَتَأْتِي أَحَادِيثُ فِي الطَّبَرَانِيِّ فِي الْمَنَاقِبِ."
            )
        )
        self.assertFalse(detect_is_ahmad_only("رَوَاهُ أَحْمَدُ وَالطَّبَرَانِيُّ فِي الْكَبِيرِ."))
        self.assertFalse(detect_is_ahmad_only("رَوَاهُ أَحْمَدُ وَالْبَزَّارُ."))
        self.assertFalse(detect_is_ahmad_only("رَوَاهُ الطَّبَرَانِيُّ فِي الْأَوْسَطِ، وَفِيهِ فُلَانٌ ضَعَّفَهُ أَحْمَدُ."))
        self.assertFalse(detect_is_ahmad_only("رَوَاهُ الطَّبَرَانِيُّ، وَفِيهِ أَحْمَدُ بْنُ مُحَمَّدٍ."))

        # 5. Haythami inline verdict taxonomy (sahih, hasan, rescued, mukhtalaf, multi-chain, daif_consensus, anti-baqiyyah)
        for note, expected in (
            ("رَوَاهُ أَحْمَدُ، وَرِجَالُهُ رِجَالُ الصَّحِيحِ.", "sahih"),
            ('رَوَاهُ أَحْمَدُ وَالْبَزَّارُ إِلَّا أَنَّهُ قَالَ: " لَمْ يُصَلِّ الضُّحَى "، وَرِجَالُهُ ثِقَاتٌ.', "sahih"),
            ("رَوَاهُ أَحْمَدُ، وَأَبُو يَعْلَى، وَرِجَالُهُمْ ثِقَاتٌ.", "sahih"),
            ("رَوَاهُ أَحْمَدُ، وَرِجَالُ أَحْمَدَ ثِقَاتٌ. قُلْتُ: وَيَأْتِي إِرْسَالُ النَّبِيِّ خَوْلَةَ.", "sahih"),
            ("رَوَاهُ أَحْمَدُ، وَرِجَالُهُ مُوَثَّقُونَ.", "hasan"),
            ("رَوَاهُ أَحْمَدُ، وَإِسْنَادُهُ حَسَنٌ.", "hasan"),
            ("رَوَاهُ الْبَزَّارُ، وَفِيهِ ابْنُ لَهِيعَةَ، وَحَدِيثُهُ حَسَنٌ.", "hasan"),
            ("رَوَاهُ أَحْمَدُ، وَفِيهِ صَالِحٌ مَوْلَى التَّوْأَمَةِ وَقَدِ اخْتَلَطَ، سَمِعَ مِنْهُ ابْنُ أَبِي ذِئْبٍ قَبْلَ الِاخْتِلَاطِ.", "hasan"),
            ("وَرِجَالُ الْكَبِيرِ ثِقَاتٌ، وَفِي إِسْنَادِ الْأَوْسَطِ السَّرِيُّ بْنُ إِسْمَاعِيلَ، وَهُوَ مَتْرُوكٌ.", "sahih"),
            ('رِجَالُهُ ثِقَاتٌ، قَالَ ابْنُ عَدِيٍّ: لَمْ أَرَ لَهُ حَدِيثًا مُنْكَرًا سِوَى حَدِيثِ كَذَا.', "sahih"),
            ("رَوَاهُ الطَّبَرَانِيُّ، وَفِيهِ عَبْدُ اللَّهِ بْنُ صَالِحٍ وَثَّقَهُ ابْنُ مَعِينٍ وَضَعَّفَهُ أَحْمَدُ.", "mukhtalaf"),
            ("رَوَاهُ الطَّبَرَانِيُّ، وَفِيهِ إِسْمَاعِيلُ بْنُ عَيَّاشٍ وَهُوَ مُخْتَلِفٌ فِي الِاحْتِجَاجِ بِهِ.", "mukhtalaf"),
            ("رَوَاهُ أَبُو يَعْلَى، وَفِي إِسْنَادِهِ كَوْثَرٌ وَهُوَ مَتْرُوكٌ.", "daif_consensus"),
            ("رَوَاهُ الطَّبَرَانِيُّ، وَفِيهِ كَثِيرُ بْنُ مَرْوَانَ، كَذَّبَهُ يَحْيَى.", "daif_consensus"),
            ("رَوَاهُ أَحْمَدُ، وَرِجَالُهُ رِجَالُ الصَّحِيحِ إِلَّا أَنَّ الْحَسَنَ لَمْ يَسْمَعْ مِنْ أَبِي هُرَيْرَةَ.", "daif_consensus"),
            ("رَوَاهُ الطَّبَرَانِيُّ، وَرِجَالُهُ ثِقَاتٌ إِلَّا أَنَّ هِنْدًا لَمْ أَرَ مَنْ وَثَّقَهَا وَلَا جَرَّحَهَا.", "daif_consensus"),
            ("رَوَاهُ الطَّبَرَانِيُّ، وَفِيهِ عَمْرُو بْنُ وَاقِدٍ وَهُوَ مَتْرُوكٌ وَرُمِيَ بِالْكَذِبِ، وَبَقِيَّةُ رِجَالِ الْكَبِيرِ رِجَالُ الصَّحِيحِ.", "daif_consensus"),
            ("رَوَاهُ الطَّبَرَانِيُّ فِي الْكَبِيرِ، وَفِيهِ أَبُو هَارُونَ لَمْ أَرَ مَنْ تَرْجَمَهُ.", "daif_consensus"),
        ):
            tier, auth, weaks, _, dr = classify_haythami_verdict(note)
            self.assertEqual(tier, expected, f"Misclassified Haythami verdict: {note!r} -> {tier} ({dr})")
            if expected == "mukhtalaf":
                self.assertTrue(auth.strip())
                self.assertGreaterEqual(len(weaks), 1)
                self.assertLessEqual(len(weaks), 3)
            elif expected == "daif_consensus":
                self.assertTrue(dr)

        # 6. Sahabi extraction & inner isnad stripping + Qudsi Quran guard
        sp_var, matn_var, _ = extract_majma_sahabi_and_matn(
            'وَلَهُ عِنْدَ أَبِي يَعْلَى: أَنَّ رَسُولَ اللَّهِ ﷺ قَالَ: " إِنَّ اللَّهَ وِتْرٌ "',
            prev_sahabi="عَلْقَمَةَ",
        )
        self.assertEqual(sp_var, "عَلْقَمَةَ")
        self.assertTrue(matn_var.startswith("أَنَّ رَسُولَ"))

        sp_inner, matn_inner, _ = extract_majma_sahabi_and_matn(
            "وَعَنْ جَمِيلِ بْنِ زَيْدٍ قَالَ: حَدَّثَنَا عَبْدُ اللَّهِ بْنُ عُمَرَ قَالَ: «تَزَوَّجَ رَسُولُ اللَّهِ ﷺ امْرَأَةً»."
        )
        self.assertIn("عمر", normalize_ar(sp_inner))
        self.assertIsNone(ISNAD_LEAK_RE.search(normalize_ar(matn_inner)[:80]))

        self.assertEqual(
            classify_majma_narration_type(
                'قَالَ رَسُولُ اللَّهِ ﷺ: قَالَ اللَّهُ تَعَالَى فِي الْقُرْآنِ كَذَا',
                normalize_ar('قال رسول الله صلى الله عليه وسلم قال الله تعالي في القران كذا'),
                "أَبِي هُرَيْرَةَ",
                "رَوَاهُ أَحْمَدُ",
            ),
            "marfu",
        )

    def test_majma_61_staged_output_certified(self) -> None:
        import json
        import re
        from pathlib import Path
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_61_majma_zawaid import MajmaZawaidParser

        staged = Path("data/staged/10_61_majma_zawaid.jsonl")
        dropped_path = Path("data/staged/10_61_majma_zawaid_dropped.jsonl")
        self.assertTrue(staged.exists(), "Run book_gate_runner --book 61 first")
        self.assertTrue(dropped_path.exists(), "Expected Majma al-Zawaid dropped quarantine file")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped = [json.loads(line) for line in dropped_path.read_text(encoding="utf-8").splitlines() if line.strip()]

        self.assertGreaterEqual(len(rows), 9300)
        self.assertGreaterEqual(len(dropped), 8900)

        by_num = {r["hadith_num"]: r for r in rows}
        dropped_by_num = {r["hadith_num"]: r for r in dropped}
        folded_in_staged: set[str] = {
            str(tk.get("hadith_num", ""))
            for r in rows
            for tk in (r.get("internal_takhrij") or [])
        }

        # Gate 4 grading coverage >= 95.0%
        total_pre = len(rows) + len(dropped) + len(
            [tk for r in rows for tk in (r.get("internal_takhrij") or []) if tk.get("narration_type") != "mutabaah_pointer"]
        )
        unknown_cnt = sum(1 for r in rows if r["grade_tier"] == "unknown")
        self.assertGreaterEqual(1.0 - (unknown_cnt / total_pre), 0.95)

        # Golden spot checks: opening #1, dropped #2, sahih #13/#21, Ahmad-only #354/#4672,
        # shared-tail #507/#508, mukhtalaf #1561, inline splits #3261/#11018/#11067/#11221/#11382,
        # irregular numbering #3555/#6324/#6984, double-slot OCR repairs #5192/#5193/#7376/#7377,
        # Badr/Uhud #10040/#10123, dense page #14861, >18776 OCR repairs #18244/#18455, final #18776
        self.assertEqual(by_num["1"]["grade_tier"], "hasan")
        self.assertIn("الْأَنْصَارِ", by_num["1"]["sahabi_name"])
        self.assertIn("عُثْمَانَ", by_num["1"]["matn_original"])
        self.assertIn("2", dropped_by_num)
        self.assertEqual(by_num["13"]["grade_tier"], "sahih")
        self.assertEqual(by_num["354"]["grade_tier"], "sahih")
        self.assertTrue(by_num["354"]["is_ahmad_only_in_majma"])
        self.assertTrue(by_num["4672"]["is_ahmad_only_in_majma"])
        self.assertIn("507", dropped_by_num)
        self.assertIn("508", dropped_by_num)
        self.assertEqual(by_num["1561"]["grade_tier"], "mukhtalaf")
        self.assertEqual(by_num["3261"]["grade_tier"], "hasan")
        self.assertEqual(by_num["3555"]["grade_tier"], "sahih")
        self.assertIn("5192", dropped_by_num)
        self.assertIn("5193", dropped_by_num)
        self.assertIn("6324", dropped_by_num)
        self.assertEqual(by_num["6984"]["grade_tier"], "sahih")
        self.assertEqual(by_num["7376"]["grade_tier"], "sahih")
        self.assertIn("7377", dropped_by_num)
        self.assertEqual(by_num["7454"]["grade_tier"], "sahih")
        self.assertIn("7542", dropped_by_num)
        self.assertIn("11939", dropped_by_num)
        self.assertEqual(by_num["10040"]["grade_tier"], "sahih")
        self.assertIn("10123", by_num)
        self.assertIn("11018", dropped_by_num)
        self.assertIn("11067", dropped_by_num)
        self.assertIn("11221", by_num)
        self.assertEqual(by_num["11382"]["grade_tier"], "sahih")
        self.assertEqual(by_num["14861"]["grade_tier"], "sahih")
        self.assertIn("18244", dropped_by_num)
        self.assertEqual(by_num["18455"]["grade_tier"], "sahih")
        self.assertEqual(by_num["18776"]["grade_tier"], "hasan")
        # Deduped #47 & #18775 cleanly preserved inside internal_takhrij
        self.assertIn("47", folded_in_staged)
        self.assertIn("18775", folded_in_staged)

        # Global cleanliness invariants across ALL staged Majma al-Zawaid rows
        ahmad_only_staged = 0
        for r in rows:
            mo = r["matn_original"]
            self.assertNotEqual(r["grade_tier"], "daif_consensus")
            self.assertGreaterEqual(len(normalize_ar(mo).split()), 2, f"Empty matn in #{r['hadith_num']}")
            self.assertNotIn("<span", mo.lower())
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("(*)", mo, f"Footnote marker leak in #{r['hadith_num']}")
            self.assertNotIn("_________", mo)
            self.assertIsNone(ISNAD_LEAK_RE.search(r["matn_clean"][:80]), f"Isnad leak in #{r['hadith_num']}")
            if r["narration_type"] in ("marfu", "qudsi", "mawquf"):
                self.assertTrue(r["sahabi_name"].strip(), f"Empty sahabi on musnad #{r['hadith_num']}")
            if r["grade_tier"] == "mukhtalaf":
                self.assertTrue(r["grade_authenticated_by"].strip())
                self.assertGreaterEqual(len(r["grade_weakened_list"]), 1)
                self.assertLessEqual(len(r["grade_weakened_list"]), 3)
            if r.get("is_ahmad_only_in_majma"):
                ahmad_only_staged += 1

        self.assertGreaterEqual(ahmad_only_staged, 1200)
        self.assertEqual(MajmaZawaidParser.book_id, 61)

    def test_sahih_mawarid_14440_parser_helpers_and_rules(self) -> None:
        from scripts.pipeline.parsers.p_14440_sahih_mawarid import (
            _classify_mawarid_narration_type,
            _extract_mawarid_speaker_and_matn,
            _strip_footnote_markers_preserving_quran,
            classify_albani_verdict,
        )

        # 1. Al-Albani verdict classification (standard, OCR typo 'صحح', bare quote, inheritance, 2-line #1658)
        self.assertEqual(classify_albani_verdict('صحيح - "الصحيحة" (١٣٣٦).')[0], "sahih")
        self.assertEqual(classify_albani_verdict('صحح - "أحكام الجنائز" (١٥٧ - ١٥٨).')[0], "sahih")
        self.assertEqual(classify_albani_verdict('حسن صحيح - "التعليق الرغيب" (٤/ ٢٥٥).')[0], "sahih")
        self.assertEqual(classify_albani_verdict('صحيح لغيره المرفوع فقط، والقصة ضعيفة... | منكر بل باطل - "الإرواء" (٧/ ٢٠٩).')[0], "sahih")
        self.assertEqual(classify_albani_verdict('"صحيح أبي داود" (١٣٤٤).')[0], "sahih")
        self.assertEqual(classify_albani_verdict('حسن - "التعليقات الحسان" (٩/ ٢٤٦).')[0], "hasan")
        self.assertEqual(classify_albani_verdict('حسن لغيره - "الصحيحة" (١٥٤).')[0], "hasan")
        self.assertEqual(classify_albani_verdict("انظر ما قبله.", prev_grade="hasan")[0], "hasan")
        self.assertEqual(classify_albani_verdict("")[0], "sahih")

        # 2. Footnote marker stripping: removes '(١)'/'(٣)' even after 'الحديث', protects multi-line ﴿...(١٥)...﴾ & 'رواية (١٨٢)'
        q_txt = "تلا: ﴿مَنْ كَانَ يُرِيدُ\nلَا يُبْخَسُونَ (١٥) أُولَئِكَ﴾ ثم ساق الحديث (٣) وفي رواية (١٨٢) كذا (١)."
        cleaned, found = _strip_footnote_markers_preserving_quran(q_txt, {1, 3})
        self.assertIn("(١٥)", cleaned)
        self.assertIn("(١٨٢)", cleaned)
        self.assertNotIn("(٣)", cleaned)
        self.assertNotIn("(١)", cleaned)
        self.assertEqual(found, [3, 1])

        # 3. Speaker / Sahabi extraction (relative chain, multi-link, dual parallel, inherited 'عنها', #2129, #405, #2022, bracketed)
        s1, m1 = _extract_mawarid_speaker_and_matn(["عن عبد الله بن بريدة، عن أبيه، قال: قال رسول الله - ﷺ -:", '"الوتر حق".'])
        self.assertEqual(s1, "بريدة بن الحصيب")
        self.assertTrue(m1.startswith("قال:"))

        s2, m2 = _extract_mawarid_speaker_and_matn(["عن عائشة، وعن أَبي هريرة:", '"إذا توضأ أحدكم..."'])
        self.assertIn("عائشة", s2)
        self.assertIn("هريرة", s2)

        s3, m3 = _extract_mawarid_speaker_and_matn(["وفي لفظ عروة عنها:", '"من مس فرجه؛ فليعد الوضوء".'], prev_sahabi="بُسرة")
        self.assertEqual(s3, "بُسرة")
        self.assertFalse(m3.startswith("ا:"))

        s4, _ = _extract_mawarid_speaker_and_matn(["و[في طريق أخرى] عن أَبي مسلم [الخولاني]، قال:", "قلت لمعاذ..."])
        self.assertEqual(s4, "أَبي مسلم الخولاني")

        s5, m5 = _extract_mawarid_speaker_and_matn(["حدثنا بريدة بن الحُصيب:", "أن النبي - ﷺ - سمع رجلًا يقول..."])
        self.assertEqual(s5, "بريدة بن الحُصيب")
        self.assertNotIn("حدثنا", m5)

        s6, m6 = _extract_mawarid_speaker_and_matn(["[عن الجارود]، أنَّ رسول الله - ﷺ - قال:", '"ضالة المسلم حرق النار".'])
        self.assertEqual(s6, "الجارود")
        self.assertTrue(m6.startswith("أنَّ رسول الله"))

        # 4. Narration-type precision (Qudsi vs Quranic/narrative guards, 'للنبي' Marfu, Albani explicit Mawquf)
        self.assertEqual(
            _classify_mawarid_narration_type('قال رسول الله - ﷺ -، عن الله جلّ وعلا: "الكبرياء ردائي..."', "صحيح"),
            "qudsi",
        )
        self.assertEqual(
            _classify_mawarid_narration_type('قال الله لملائكته: قبضتم ولد عبدي؟ قال رسول الله - ﷺ -...', "حسن"),
            "qudsi",
        )
        self.assertEqual(
            _classify_mawarid_narration_type("قال النبي - ﷺ -: أما قال الله: ﴿وَأُولَاتُ الْأَحْمَالِ﴾", "صحيح"),
            "marfu",
        )
        self.assertEqual(
            _classify_mawarid_narration_type("فولى المسلمون مدبرين، كما قال الله جلّ وعلا، فقال رسول الله - ﷺ -:", "صحيح"),
            "marfu",
        )
        self.assertEqual(
            _classify_mawarid_narration_type("أن رجلًا أجنب فمات، فذُكر للنبي؟ فقال: ما لهم قتلوه", "حسن"),
            "marfu",
        )
        self.assertEqual(
            _classify_mawarid_narration_type('قال رسول الله - ﷺ -: "يبصر أحدكم القذاة..."', 'صحيح - "الصحيحة" (٣٣)؛ والأصح - أو الصحيح - أنه موقوف.'),
            "mawquf",
        )

    def test_sahih_mawarid_14440_staged_output_certified(self) -> None:
        import json
        import re
        from pathlib import Path
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_14440_sahih_mawarid import QURAN_SPAN_RE, SahihMawaridParser

        staged = Path("data/staged/12_14440_sahih_mawarid.jsonl")
        dropped_path = Path("data/staged/12_14440_sahih_mawarid_dropped.jsonl")
        self.assertTrue(staged.exists(), "Run book_gate_runner --book 14440 first")
        self.assertTrue(dropped_path.exists(), "Expected Sahih Mawarid dropped file (empty)")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped = [json.loads(line) for line in dropped_path.read_text(encoding="utf-8").splitlines() if line.strip()]

        self.assertGreaterEqual(len(rows), 2200)
        self.assertEqual(len(dropped), 0, "Sahih Mawarid al-Zam'an must have 0 consensus-weak dropped entries")

        by_num = {r["hadith_num"]: r for r in rows}

        # Exact 1..2,237 (100.0%) numbering accountability across staged + internal_takhrij
        accounted: set[int] = set()
        for r in rows:
            accounted.add(int(r["hadith_num"]))
            for tk in r.get("internal_takhrij") or []:
                accounted.add(int(tk["hadith_num"]))
        missing = [n for n in range(1, 2238) if n not in accounted]
        self.assertEqual(missing, [], f"Missing Sahih Mawarid hadith numbers: {missing[:15]}")

        # Key structural spot checks: opening #1, family chains (#2, #8), long multi-verdict #81,
        # Mustadrak #193/#446/#1460/#1692/#2129, inline #447/#2118, OCR typo repairs #629/#1569/#1692,
        # single-numbered #798/#912/#920, no-dash #1754, inline-verdict #2101, displaced-verdict #1460,
        # 2-line caveat #1658, Quranic verse (١٥) preservation #2119, final #2237
        self.assertEqual(by_num["1"]["grade_tier"], "sahih")
        self.assertIn("عمر", by_num["1"]["sahabi_name"])
        self.assertIn("سُعدى", by_num["2"]["sahabi_name"])
        self.assertIn("أبو عمرة", by_num["8"]["sahabi_name"])
        self.assertEqual(by_num["81"]["grade_tier"], "sahih")
        self.assertNotIn("صحيح لغيره", by_num["81"]["matn_original"])
        self.assertNotIn("ضعيف جدًّا", by_num["81"]["matn_original"])
        self.assertEqual(by_num["166"]["narration_type"], "marfu")
        self.assertIn("عائشة", by_num["193"]["sahabi_name"])
        self.assertEqual(by_num["222"]["grade_tier"], "sahih")
        self.assertEqual(by_num["405"]["sahabi_name"], "وائل بن حجر")
        self.assertNotIn("حدثنا", by_num["405"]["matn_original"])
        self.assertEqual(by_num["447"]["grade_tier"], "sahih")
        self.assertEqual(by_num["629"]["grade_tier"], "sahih")
        self.assertEqual(by_num["658"]["narration_type"], "marfu")
        self.assertIn("لعن الله زائرات القبور", by_num["658"]["matn_original"])
        self.assertEqual(by_num["965"]["narration_type"], "marfu")
        self.assertIn("العمرى سبيلها سبيل الميراث", by_num["965"]["matn_original"])
        self.assertEqual(by_num["1299"]["narration_type"], "marfu")
        self.assertEqual(by_num["1460"]["grade_tier"], "sahih")
        self.assertIn("كشف", by_num["1460"]["grade_note_ar"])
        self.assertEqual(by_num["1549"]["narration_type"], "mawquf")
        self.assertEqual(by_num["1569"]["grade_tier"], "sahih")
        self.assertEqual(by_num["1658"]["grade_tier"], "sahih")
        self.assertIn("باطل", by_num["1658"]["grade_note_ar"])
        self.assertEqual(by_num["1692"]["grade_tier"], "sahih")
        self.assertEqual(by_num["1754"]["grade_tier"], "sahih")
        self.assertEqual(by_num["2022"]["sahabi_name"], "بريدة بن الحُصيب")
        self.assertEqual(by_num["2039"]["grade_tier"], "sahih")
        self.assertNotIn("سلمان الفارسي", by_num["2039"]["matn_original"])
        self.assertEqual(by_num["2101"]["grade_tier"], "sahih")
        self.assertNotIn("الصحيحة", by_num["2101"]["matn_original"])
        self.assertEqual(by_num["2118"]["grade_tier"], "sahih")
        self.assertIn("(١٥)", by_num["2119"]["matn_original"])
        self.assertEqual(by_num["2129"]["sahabi_name"], "أَبي مسلم الخولاني")
        self.assertEqual(by_num["2208"]["narration_type"], "marfu")
        self.assertEqual(by_num["2237"]["narration_type"], "qudsi")
        self.assertNotIn("وهذا آخر", by_num["2237"]["matn_original"])

        # Qudsi precision: authentic Qudsis present & Quranic/narrative citations (#1112, #1425, #1602) NOT false Qudsis
        for qhn in ("44", "526", "535", "582", "583", "589", "594", "600", "621", "796", "1432", "1473", "1706", "1972", "2032", "2113", "2237"):
            self.assertEqual(by_num[qhn]["narration_type"], "qudsi", f"Expected qudsi on #{qhn}")
        for non_q in ("1112", "1425", "1602"):
            self.assertEqual(by_num[non_q]["narration_type"], "marfu", f"False qudsi on #{non_q}")

        # Global cleanliness invariants across ALL 2,201 staged Sahih Mawarid rows
        for r in rows:
            mo = r["matn_original"]
            mc = r["matn_clean"]
            self.assertIn(r["grade_tier"], ("sahih", "hasan"))
            self.assertGreaterEqual(len(normalize_ar(mo).split()), 4, f"Too-short matn in #{r['hadith_num']}")
            self.assertTrue(r["sahabi_name"].strip(), f"Empty sahabi_name in #{r['hadith_num']}")
            self.assertNotIn("<span", mo.lower())
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("_________", mo)
            self.assertNotIn("ليس تحته", mo)
            self.assertNotIn("* * *", mo)
            self.assertIsNone(re.search(r"\(\s*قلت\s*\)", mo), f"Editorial (قلت) leaked in #{r['hadith_num']}")
            self.assertIsNone(ISNAD_LEAK_RE.search(mc[:80]), f"Isnad leak in #{r['hadith_num']}")
            self.assertIsNone(
                re.match(r"^(?:عن|وعن)\s+(?!النبي|رسول|نبي|الله|رب)", mc),
                f"Unstripped leading 'عن' in #{r['hadith_num']}",
            )
            no_q = QURAN_SPAN_RE.sub(" ", mo)
            stray_fn = [m.group(0) for m in re.finditer(r"\(([٠-٩0-9]{1,2})\)", no_q)]
            self.assertEqual(stray_fn, [], f"Stray footnote marker {stray_fn} in #{r['hadith_num']}")
            self.assertIn("كتاب", r["chapter_ar"], f"Missing Kitab in chapter_ar #{r['hadith_num']}")

        self.assertEqual(SahihMawaridParser.book_id, 14440)

    def test_matalib_22804_parser_helpers_and_rules(self) -> None:
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_22804_matalib_aliyah import (
            clean_matalib_text,
            classify_matalib_narration_type,
            classify_matalib_verdict,
            extract_matalib_speaker_and_matn,
            separate_matalib_remarks,
        )

        # 1. Text cleaning: <tit/...>, ⦗...⦘, (*), [مح ١], [[...]] unwrap, folio '/', poetry meter, colophon, orphaned diacritic
        raw_dirty = (
            "[[قَالَ أَبُو يَعْلَى]] / ⦗٥٠٦⦘ &lt;tit/٢&gt; (*)[مح ١] قَالَ: سَمِعْتُ رَسُولَ اللَّهِ ﷺ\n"
            "ْ بَكْرَ بْنَ وَائِلٍ يَلُونَهُمْ\n"
            "[البحر الطويل]\n"
            "انتهى المجلد السابع ويليه المجلد الثامن وأوله آخر الفرائض"
        )
        cleaned = clean_matalib_text(raw_dirty)
        self.assertNotIn("[[", cleaned)
        self.assertNotIn("⦗", cleaned)
        self.assertNotIn("(*)", cleaned)
        self.assertNotIn("[مح", cleaned)
        self.assertNotIn("<tit", cleaned)
        self.assertNotIn("البحر الطويل", cleaned)
        self.assertNotIn("انتهى المجلد", cleaned)
        self.assertIn("بَكْرَ بْنَ وَائِلٍ", cleaned)
        self.assertFalse(cleaned.splitlines()[1].startswith("ْ"))

        # 2. Remark separation: top-down (#2093 'هذا اسناده حسن'), rightmost scholarly 'قلت' (#1076),
        #    dialogue 'قال: قلت' guard (#3223), inline trailing takhrij/verdict (#2462), and word-boundary 'به' guard (#184 'ثَوْبَهِ')
        body_2093, rems_2093 = separate_matalib_remarks(
            [
                "وَقَالَ مُسَدَّدٌ حَدَّثَنَا حَمَّادٌ عَنْ مَسْرُوقٍ قَالَ جَاءَ رَجُلٌ إِلَى ابْنِ مَسْعُودٍ ﵁ يَكُونُونَ اثْنَيْ عَشَرَ نَقِيبًا",
                "هَذَا اسناده حَسَنٌ",
                "وَقَالَ أَبُو يَعْلَى حَدَّثَنَا شَيْبَانُ بِهِ",
            ]
        )
        self.assertNotIn("اسناده", body_2093)
        self.assertNotIn("شيبان", normalize_ar(body_2093))
        self.assertTrue(any("حسن" in normalize_ar(r) for r in rems_2093))

        body_1076, rems_1076 = separate_matalib_remarks(
            [
                "قَالَتْ قُلْتُ يَا رَسُولَ اللَّهِ إِنِّي كُنْتُ صَائِمَةً فَقَالَ أَتِمِّي صَوْمَكِ قُلْتُ أَخْرَجَهُ أَحْمَدُ وَفِي هَذَا زِيَادَةٌ"
            ]
        )
        self.assertIn("قُلْتُ يَا رَسُولَ اللَّهِ", body_1076)
        self.assertNotIn("أَخْرَجَهُ أَحْمَدُ", body_1076)
        self.assertTrue(any("أَخْرَجَهُ أَحْمَدُ" in r for r in rems_1076))

        body_3223, rems_3223 = separate_matalib_remarks(
            ["عَنْ عُرْوَةَ قَالَ: قُلْتُ لِعَبْدِ اللَّهِ بْنِ عُمَرَ ﵁: يَا أَبَا عَبْدِ الرَّحْمَنِ، أَيُعْتَمَرُ فِي رَجَبٍ؟"]
        )
        self.assertIn("قُلْتُ لِعَبْدِ اللَّهِ", body_3223)
        self.assertEqual(rems_3223, [])

        body_2462, rems_2462 = separate_matalib_remarks(
            ['قَالَ رَسُولُ اللَّهِ ﷺ: وَإِنْ كَانَتْ وَاحِدَةً. رواه الْبُخَارِيُّ مِنْ وَجْهٍ آخَرَ، وَهِيَ زِيَادَةٌ مُنْكَرَةٌ، وَسَعِيدٌ فِيهِ ضَعْفٌ.']
        )
        self.assertNotIn("زياده منكره", normalize_ar(body_2462))
        self.assertTrue(any("زياده منكره" in normalize_ar(r) for r in rems_2462))

        body_184, rems_184 = separate_matalib_remarks(
            [
                "قَالَ مُسَدَّدٌ:",
                "حَدَّثَنَا يَحْيَى، عَنْ شُعْبَةَ، عَنْ سَعْدٍ ﵁ أَنَّهُ كَانَ يَحُكُّ الْمَنِيَّ مِنْ ثَوْبَهِ",
            ]
        )
        self.assertIn("ثَوْبَهِ", body_184)
        self.assertEqual(rems_184, [])

        # 3. Ibn Hajar verdict taxonomy: authentic, Ibn Hibban propagation, rescues (#1336), #3393 guard, mukhtalaf, daif_consensus
        for v_txt, expected in (
            ("هَذَا إِسْنَادٌ صَحِيحٌ", "sahih"),
            ("مَوْقُوفٌ صَحِيحٌ", "sahih"),
            ("وَصَحَّحَهُ ابْنُ حِبَّانَ مِنْ حَدِيثِ جَرِيرٍ، بِهِ.", "sahih"),
            ("هَذَا اسناده حَسَنٌ", "hasan"),
            ("هَذَا مرسل حسن يؤدي الَّذِي قَبْلَهُ فَاعْتَضَدَ كُلٌّ مِنْهُمَا بِالْآخَرِ لِاخْتِلَافِ الْمَخْرَجَيْنِ", "hasan"),
            ("قُلْتُ: روى أحمد من هَذِهِ الْقِطْعَةَ الْأَخِيرَةَ بِإِسْنَادٍ غَيْرِ هَذَا مُنْقَطِعٍ.", "unknown"),
            ("هَذَا إِسْنَادُ حَسَنٌ إِلَّا أَنْ مُحَمَّدَ بْنَ عَمْرٍو لَمْ يَسْمَعْ فَإِنْ كَان الضَّمِيرُ فِي جَدِّهِ تَوقَفَ عَلَى سَمَاعِ أَبِي بَكْرٍ", "mukhtalaf"),
            ("عَاصِمٌ مُخْتَلَفٌ فِيهِ", "mukhtalaf"),
            ("(إِسْنَادُهُ) صَحِيحٌ، وَقَدِ اسْتَنْكَرَهُ يَعْقُوبُ بْنُ سُفْيَانَ.", "mukhtalaf"),
            ("هَذَا حَدِيثٌ مَوْضُوعٌ", "daif_consensus"),
            ("رِجَالُهُ ثِقَاتٌ إِلَّا أَنَّهُ مُنْقَطِعٌ بَيْنَ مَكْحُولٍ وَالصَّحَابِيِّ ﵁", "daif_consensus"),
            ("قُلْتُ: عَمْرُو بْنُ الْحُصَيْنِ مَتْرُوكٌ، وَلِلْحَدِيثِ شَاهِدٌ عَنْ أَنَسٍ ... إِلَّا الْمُبْهَمَ", "daif_consensus"),
            ("رواه البخاري دون قوله ... وهي زيادة منكرة وسعيد فيه ضعف", "daif_consensus"),
        ):
            tier, auth, weaks, _, dr, _ = classify_matalib_verdict(v_txt)
            self.assertEqual(tier, expected, f"Misclassified Matalib verdict: {v_txt!r} -> {tier} ({dr})")
            if expected == "mukhtalaf":
                self.assertTrue(auth.strip())
                self.assertGreaterEqual(len(weaks), 1)
                self.assertLessEqual(len(weaks), 3)
            elif expected == "daif_consensus":
                self.assertTrue(dr)

        # 4. Speaker & Matn extraction: Taraddi, dual-chain (#144), mid-Matn 'أنا' (#2153), 'الحجاج' (#324), Ziyadah vs full Matn (#56)
        _, sp_144, matn_144 = extract_matalib_speaker_and_matn(
            "وَقَالَ أَبُو يَعْلَى: حَدَّثَنَا فُلَانٌ عَنْ عَائِشَةَ ﵂، وعَنْ عَمْرِو بْنِ شُعَيْبٍ، عَنْ أَبِيهِ، عَنْ جَدِّهِ ﵄، قَالَا: مَنْ نَامَ فَعَلَيْهِ الْوُضُوءُ"
        )
        self.assertIn("عَائِشَةَ", sp_144)
        self.assertTrue(matn_144.startswith("قَالَا:"))
        self.assertIsNone(ISNAD_LEAK_RE.search(normalize_ar(matn_144)[:80]))

        _, sp_2153, matn_2153 = extract_matalib_speaker_and_matn(
            "وَقَالَ إِسْحَاقُ: أَخْبَرَنَا جَرِيرٌ، عَنْ حُذَيْفَةَ ﵁ قَالَ: مَا أَنَا بِالْمُثْنِي عَلَى وَالٍ، سَمِعْتُ رَسُولَ اللَّهِ ﷺ يَقُولُ: يُؤْتَى بِالْوُلَاةِ"
        )
        self.assertIn("حُذَيْفَة", sp_2153)
        self.assertIn("مَا أَنَا بِالْمُثْنِي", matn_2153)

        _, sp_324, matn_324 = extract_matalib_speaker_and_matn(
            "وَقَالَ أَبُو يَعْلَى حَدَّثَنَا عَبْدَانُ ثنا عَبْدُ الْوَاحِدِ عَنِ الْحَجَّاجِ بْنِ أَرْطَاةَ قَالَ (سَأَلْتُ عَطَاءً عَنِ الْقَوْمِ يَغْرِقُونَ)"
        )
        self.assertEqual(sp_324, "الْحَجَّاجِ بْنِ أَرْطَاةَ")
        self.assertIn("سَأَلْتُ عَطَاءً", matn_324)

        _, sp_sub, matn_sub = extract_matalib_speaker_and_matn(
            "حَدَّثَنَا يَزِيدُ أنا هِشَامٌ نَحْوَهُ وَزَادَ وَكَانَ يَكْرَهُ صَوْمَ الِاثْنَيْنِ وَالْخَمِيسِ",
            inherited_sahabi="أنس",
            is_sub_route=True,
        )
        self.assertEqual(sp_sub, "أنس")
        self.assertTrue(matn_sub.startswith("وَزَادَ"))
        self.assertIsNone(ISNAD_LEAK_RE.search(normalize_ar(matn_sub)[:80]))

        # 5. Narration-type precision: Qudsi vs Quranic citation guards (#1750, #1804, #4620)
        self.assertEqual(
            classify_matalib_narration_type(
                raw_body="عَنْ أَنَسٍ ﵁ قَالَ: قَالَ رَسُولُ اللَّهِ ﷺ: يَقُولُ اللَّهُ ﷿: مَنْ تَأَلَّى عَلَى عَبْدِي",
                matn_orig="قَالَ: قَالَ رَسُولُ اللَّهِ ﷺ: يَقُولُ اللَّهُ ﷿: مَنْ تَأَلَّى عَلَى عَبْدِي",
                matn_norm=normalize_ar("قال قال رسول الله صلى الله عليه وسلم يقول الله عز وجل من تالى على عبدي"),
                sahabi_name="أَنَسٍ",
                remark_text="",
                verdict_type_hint="",
            ),
            "qudsi",
        )
        for q_guard in (
            "فَقَالَ أَلَيْسَ قَدْ قَالَ اللَّهُ تَعَالَى من قبل أن يتماسا",
            "دَعْنَا نَنْتَفِعْ بِهَا كَمَا قَالَ اللَّهُ ﷿ فَسَكَتَ ﷺ",
            "أَنَا الَّذِي قَالَ اللَّهُ تَعَالَى: (وَلَدَيْنَا مَزِيدٌ) قَالَ رَسُولُ اللَّهِ ﷺ",
        ):
            self.assertEqual(
                classify_matalib_narration_type(
                    raw_body=f"عَنْ جَابِرٍ ﵁ قَالَ رَسُولُ اللَّهِ ﷺ: {q_guard}",
                    matn_orig=f"قَالَ رَسُولُ اللَّهِ ﷺ: {q_guard}",
                    matn_norm=normalize_ar(f"قال رسول الله صلى الله عليه وسلم {q_guard}"),
                    sahabi_name="جَابِرٍ",
                    remark_text="",
                    verdict_type_hint="",
                ),
                "marfu",
                f"False Qudsi on Quranic citation: {q_guard}",
            )

    def test_matalib_22804_staged_output_certified(self) -> None:
        import json
        import re
        from pathlib import Path
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_22804_matalib_aliyah import MatalibAliyahParser

        staged = Path("data/staged/11_22804_matalib_aliyah.jsonl")
        dropped_path = Path("data/staged/11_22804_matalib_aliyah_dropped.jsonl")
        self.assertTrue(staged.exists(), "Run book_gate_runner --book 22804 first")
        self.assertTrue(dropped_path.exists(), "Expected Matalib Aliyah dropped quarantine file")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped = [json.loads(line) for line in dropped_path.read_text(encoding="utf-8").splitlines() if line.strip()]

        self.assertGreaterEqual(len(rows), 4500)
        self.assertGreaterEqual(len(dropped), 250)

        by_num = {r["hadith_num"]: r for r in rows}
        dropped_by_num = {r["hadith_num"]: r for r in dropped}

        # Exact 100.0% numbering accountability across 1..4,627 minus ONLY:
        # - 8 verified Dar al-Asimah print gaps {455, 574, 966, 1142, 1293, 1835, 1919, 4166}
        # - 1 print-numbered pure cross-reference {2341: وحديث ابن عمر في السمك في تفسير المائدة}
        known_non_hadith = {455, 574, 966, 1142, 1293, 1835, 1919, 2341, 4166}
        accounted: set[int] = set()
        seen_num_strs: set[str] = set()
        for r in rows + dropped:
            hstr = str(r["hadith_num"])
            self.assertNotIn(hstr, seen_num_strs, f"Duplicate hadith_num string: {hstr}")
            seen_num_strs.add(hstr)
            m = re.match(r"^(\d+)", hstr)
            self.assertIsNotNone(m, f"Non-numeric hadith_num: {hstr}")
            val = int(m.group(1))
            self.assertLessEqual(val, 4627, f"Out-of-range OCR number not repaired: {hstr}")
            accounted.add(val)
            for tk in r.get("internal_takhrij") or []:
                m2 = re.match(r"^(\d+)", str(tk.get("hadith_num", "")))
                if m2:
                    accounted.add(int(m2.group(1)))

        missing = [n for n in range(1, 4628) if n not in accounted and n not in known_non_hadith]
        self.assertEqual(missing, [], f"Missing Matalib Aliyah hadith numbers: {missing[:15]}")

        # Key structural recoveries & repairs
        self.assertIn("1", by_num)
        self.assertIn("8", by_num)  # stitched bare shared-Matn lead-in
        self.assertIn("170", by_num)  # empty rest on line 0 ('١٧٠ -[١]')
        self.assertIn("ثَوْبَهِ", by_num["184"]["matn_original"])  # word-boundary 'به' fix
        self.assertEqual(by_num["324"]["sahabi_name"], "الْحَجَّاجِ بْنِ أَرْطَاةَ")
        self.assertIn("سَأَلْتُ عَطَاءً", by_num["324"]["matn_original"])
        for pg_hn in ("569", "1117", "2921", "3547", "4103", "4314", "4458", "4586"):
            self.assertTrue(int(pg_hn) in accounted, f"Missing NUM ⦗PG⦘ no-dash hadith #{pg_hn}")
        for ocr_hn in ("1000", "1001", "1006", "1013", "4374", "4615", "4622", "4627"):
            self.assertTrue(int(ocr_hn) in accounted, f"Missing OCR-repaired hadith #{ocr_hn}")
        self.assertIn("بَكْرَ بْنَ وَائِلٍ", by_num["4154"]["matn_original"])  # page-end '٤١٥٤ -' + inline <span> unwrap
        self.assertIn("فَاطِمَةُ", by_num["3932"]["matn_original"])
        self.assertIn("مَيْمُونَةَ", by_num["2342"]["matn_original"])
        self.assertEqual(by_num["1336"]["grade_tier"], "hasan")  # rescued corroborated mursal
        self.assertEqual(by_num["2093"]["grade_tier"], "hasan")  # top-down 'هذا اسناده حسن'
        self.assertEqual(by_num["2457"]["grade_tier"], "sahih")  # propagated 'وصححه ابن حبان' from #2457/2
        self.assertEqual(by_num["4594"]["grade_tier"], "sahih")  # propagated 'وصححه ابن حبان' from #4594/3
        self.assertIn("3393", by_num)  # rescued from 'بإسناد غير هذا منقطع'
        self.assertTrue(
            any(str(tk.get("hadith_num")) == "1032" for tk in (by_num["1033"].get("internal_takhrij") or []))
        )

        # Mukhtalaf & Dropped Quarantine precision
        for mhn in ("254", "859", "3518", "3623", "4248"):
            self.assertEqual(by_num[mhn]["grade_tier"], "mukhtalaf", f"Expected mukhtalaf on #{mhn}")
            self.assertTrue(by_num[mhn]["grade_authenticated_by"].strip())
            self.assertGreaterEqual(len(by_num[mhn]["grade_weakened_list"]), 1)
            self.assertLessEqual(len(by_num[mhn]["grade_weakened_list"]), 3)
        for dhn in ("245", "563", "1370", "1449", "2462", "3365", "4558"):
            self.assertIn(dhn, dropped_by_num, f"Expected consensus-weak #{dhn} in dropped quarantine")
            self.assertEqual(dropped_by_num[dhn]["grade_tier"], "daif_consensus")

        # Qudsi precision: authentic Qudsi preserved & Quranic citations (#1750, #1804, #4620) NOT false Qudsis
        for qhn in ("215", "306", "2463", "2896", "3001", "3297", "3314", "3411"):
            self.assertEqual(by_num[qhn]["narration_type"], "qudsi", f"Expected qudsi on #{qhn}")
        for non_q in ("1750", "1804", "4620"):
            if non_q in by_num:
                self.assertEqual(by_num[non_q]["narration_type"], "marfu", f"False qudsi on #{non_q}")

        # Global cleanliness invariants across ALL 4,563 staged Matalib Aliyah rows
        non_maqtu_total = 0
        non_maqtu_with_sah = 0
        for r in rows:
            mo = r["matn_original"]
            mc = r["matn_clean"]
            self.assertNotEqual(r["grade_tier"], "daif_consensus")
            self.assertGreaterEqual(len(normalize_ar(mo).split()), 2, f"Empty matn in #{r['hadith_num']}")
            self.assertNotIn("<span", mo.lower())
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("⦗", mo)
            self.assertNotIn("⦘", mo)
            self.assertNotIn("[[", mo)
            self.assertNotIn("(*)", mo)
            self.assertNotIn("انتهى المجلد", mo)
            self.assertIsNone(ISNAD_LEAK_RE.search(mc[:140]), f"Isnad leak in #{r['hadith_num']}: {mc[:100]}")
            self.assertIsNone(re.match(r"^[\uFD40-\uFD4F]", mo), f"Leading taraddi in #{r['hadith_num']}")
            if r["narration_type"] in ("marfu", "qudsi", "mawquf"):
                non_maqtu_total += 1
                if r["sahabi_name"].strip():
                    non_maqtu_with_sah += 1

        self.assertGreaterEqual(non_maqtu_with_sah / non_maqtu_total, 0.995)
        self.assertEqual(MatalibAliyahParser.book_id, 22804)

    def test_mustadrak_1200_parser_helpers_and_rules(self) -> None:
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_1200_mustadrak import (
            _ParaLine,
            _is_bare_leadin_chain,
            _is_ref_only_stub,
            classify_mustadrak_narration_type,
            classify_mustadrak_verdict,
            clean_mustadrak_text,
            extract_mustadrak_sahabi_and_matn,
            separate_hakim_commentary,
            stitch_mustadrak_footnotes,
        )

        # 1. Text cleaning & footnote stitching with '=' cross-page continuations
        cleaned = clean_mustadrak_text(
            '<span data-type="title" id="toc-1" data-level="1">كِتَابُ الْإِيمَانِ</span>\n'
            'قَالَ رَسُولُ اللهِ ﷺ: &quot;إِنَّمَا الْأَعْمَالُ&quot; (^١).\n* * *\n﷽'
        )
        self.assertNotIn("<span", cleaned)
        self.assertNotIn("&quot;", cleaned)
        self.assertNotIn("(^١)", cleaned)
        self.assertNotIn("* * *", cleaned)
        self.assertNotIn("﷽", cleaned)
        self.assertIn('"إِنَّمَا الْأَعْمَالُ"', cleaned)

        fn_map = stitch_mustadrak_footnotes(
            [
                (156, '(^١) إتحاف المهرة (١/ ١٠ - ٥).\n(^٢) قال الذهبي في التلخيص: "قلت: =\n'),
                (157, '= إسناده صحيح على شرطهما".\n(^١) في (ز): كذا.'),
            ]
        )
        self.assertIn("إسناده صحيح", fn_map[(156, 2)])
        self.assertNotIn("=", fn_map[(156, 2)])
        self.assertIn("في (ز)", fn_map[(157, 1)])

        # 2. Hakim commentary separation (newline, caret-interrupted inline #5016, dual 'قد احتجا' #231, imla header)
        body_p, comm_p = separate_hakim_commentary(
            [
                _ParaLine(text='عَنْ أُسَامَةَ قَالَ: "أَحَبُّ الْقَوْمِ إِلَيَّ" (^٤). صَحِيحٌ (^٥) عَلَى شَرْطِ مُسْلِمٍ، وَلَمْ يُخَرِّجَاهُ.'),
            ],
            fn_map={},
        )
        self.assertEqual(len(body_p), 1)
        self.assertEqual(len(comm_p), 1)
        self.assertNotIn("عَلَى شَرْطِ", body_p[0].text)
        self.assertIn("صَحِيحٌ", comm_p[0].text)

        body_231, comm_231 = separate_hakim_commentary(
            [
                _ParaLine(text='عَنْ جَابِرٍ قَالَ: قَالَ رَسُولُ اللهِ ﷺ: "شَفَاعَتِي لِأَهْلِ الْكَبَائِرِ".'),
                _ParaLine(text="قَدِ احْتَجَّا جَمِيعًا بِزُهَيْرِ بْنِ مُحَمَّدٍ الْعَنْبَرِيِّ."),
            ],
            fn_map={},
        )
        self.assertEqual(len(body_231), 1)
        self.assertEqual(len(comm_231), 1)

        # 3. Four-voice grading reconciliation (Sahihayn verified vs refuted, manuscript 'ساقط' & 'وضعه في الإتحاف'
        #    scrub, cross-ref #4 scrub, shahid #436 scrub, Dhahabi severe/mild/mutaba'ah #1051, non-Hakim rescue, silent unknown)
        v_mus = classify_mustadrak_verdict(
            hakim_commentary="هذا حديث صحيح على شرط مسلم ولم يخرجاه.",
            footnotes=["بل انفرد به مسلم (١/ ٢٣٢)."],
        )
        self.assertEqual(v_mus.grade_tier, "sahih")
        self.assertEqual(v_mus.sahihayn_tag, "[في مسلم]")

        v_refuted = classify_mustadrak_verdict(
            hakim_commentary="هذا حديث صحيح على شرط مسلم ولم يخرجاه.",
            footnotes=['قال الذهبي في التلخيص: "بل أخرجه مسلم"، نقول: لم يخرجه مسلم بهذا اللفظ.'],
        )
        self.assertEqual(v_refuted.sahihayn_tag, "")
        self.assertEqual(v_refuted.grade_tier, "sahih")

        # Manuscript 'ساقط من (د)' / 'ساقط من سائر النسخ' / 'ساقط بأكمله من (م)' MUST NOT trigger daif_consensus!
        for ms_fn in (
            'قوله: "أبي" ساقط من (د)، ورواه عنه مسلم.',
            'قوله "ضرير" أثبتناه من (ز) وهو ساقط من سائر النسخ.',
            "هذا الحديث ساقط بأكمله من (م).",
            "ما بين المعقوفين ساقط عن النسخ الخطية كلها، والمثبت من الإتحاف.",
            "وضعه ابن حجر في الإتحاف في مسند عبد الله بن عمر.",
            'سيأتي في الرقاق (٨١٧٠) من حديث عيسى بن عبد الرحمن - متروك - عن زيد به.',
        ):
            v_ms = classify_mustadrak_verdict(
                hakim_commentary="هذا حديث صحيح الإسناد ولم يخرجاه.",
                footnotes=[ms_fn],
            )
            self.assertEqual(v_ms.grade_tier, "sahih", f"False drop on manuscript/editorial note: {ms_fn}")

        # Missing narrator ('بينهما راو ساقط' / 'لم يلق') on explicitly-authenticated Hakim entry -> mukhtalaf (NOT severe!)
        v_7380 = classify_mustadrak_verdict(
            hakim_commentary="هذا حديث صحيح الإسناد ولم يخرجاه.",
            footnotes=["وذلك لأن أبا زرعة الدمشقي لم يلق سعيد بن بشير، فبينهما راو ساقط."],
        )
        self.assertEqual(v_7380.grade_tier, "mukhtalaf")

        # Dhahabi severe fabrication/matruk with no non-Hakim authenticator -> daif_consensus quarantine
        v_fab = classify_mustadrak_verdict(
            hakim_commentary="هذا حديث صحيح على شرط الشيخين ولم يخرجاه.",
            footnotes=['قال الذهبي في التلخيص: "قلت: بل موضوع، وفلان كذاب".'],
        )
        self.assertEqual(v_fab.grade_tier, "daif_consensus")
        self.assertIn("الذهبي", v_fab.grade_weakened_list)

        # Dhahabi severe weakened chain WITH 'لكن تابعه عليه غيره' (#1051) OR non-Hakim authenticator -> mukhtalaf
        v_1051 = classify_mustadrak_verdict(
            hakim_commentary="هذا حديث صحيح الإسناد.",
            footnotes=['قال الذهبي في التلخيص: "قلت: فيه فلان واه، لكن تابعه عليه غيره".'],
        )
        self.assertEqual(v_1051.grade_tier, "mukhtalaf")
        self.assertTrue(1 <= len(v_1051.grade_weakened_list) <= 3)

        v_non_hakim = classify_mustadrak_verdict(
            hakim_commentary="هذا حديث صحيح الإسناد.",
            footnotes=['قال الذهبي في التلخيص: "قلت: فيه فلان منكر الحديث"، وقد صححه ابن حبان وابن خزيمة.'],
        )
        self.assertEqual(v_non_hakim.grade_tier, "mukhtalaf")
        self.assertIn("ابن حبان", v_non_hakim.grade_authenticated_by)

        # Truly silent Hakim + no critique -> honest 'unknown' for Stage B inheritance
        v_silent = classify_mustadrak_verdict(
            hakim_commentary="",
            footnotes=["إتحاف المهرة (٥/ ١١٠ - ٥١٢٠)."],
        )
        self.assertEqual(v_silent.grade_tier, "unknown")

        # 4. Forward lead-in & backward ref-only stub detection
        self.assertTrue(
            _is_bare_leadin_chain("حدثنا أبو بكر بن إسحاق وأبو العباس، قالا: ثنا أبو نعيم، ثنا سفيان.")
        )
        self.assertTrue(
            _is_ref_only_stub("ثنا بندار، ثنا عبد الوهاب، فذكره بإسناده موقوفا، عن أبي هريرة.")
        )
        self.assertTrue(
            _is_ref_only_stub("حدثنا أبو العباس، ثنا أبو أسامة، حدثني بريد بن عبد الله ........")
        )
        self.assertFalse(
            _is_ref_only_stub('حدثنا أبو العباس، عن أبي هريرة قال: "الإيمان بضع وسبعون شعبة".')
        )

        # 5. Multi-line isnad stripping, Sahabi precision (#973, #54, #2570), no mid-Matn over-chop (#4889), rajaz guard (#5597)
        sah_973, matn_973, _ = extract_mustadrak_sahabi_and_matn(
            [
                _ParaLine(
                    text="حدثنا أبو العباس، ثنا الليث، عن يزيد بن أبي حبيب، أن سويد بن قيس أخبره، عن معاوية بن حديج، أن رسول الله ﷺ صلى يوما فسلم."
                )
            ]
        )
        self.assertIn("معاويه بن حديج", normalize_ar(sah_973))
        self.assertTrue(normalize_ar(matn_973).startswith("ان رسول الله"))
        self.assertIsNone(ISNAD_LEAK_RE.search(normalize_ar(matn_973)[:80]))

        sah_4889, matn_4889, _ = extract_mustadrak_sahabi_and_matn(
            [_ParaLine(text="أخبرنا أبو بكر، عن جده قال: توفيت خديجة ﵂ قبل الهجرة بسنة.")]
        )
        self.assertIn("توفيت خديجه", normalize_ar(matn_4889))

        sah_5597, matn_5597, has_is_5597 = extract_mustadrak_sahabi_and_matn(
            [_ParaLine(text="أَنَا أَبُو طَلْحَةَ وَاسْمِي زَيْدٌ … وَكُلُّ يَوْمٍ فِي سِلَاحِي صَيْدٌ")]
        )
        self.assertFalse(has_is_5597)
        self.assertIn("أَبُو طَلْحَةَ", matn_5597)

        # 6. Qudsi vs Quranic-citation guard (#2687 vs #3697)
        self.assertEqual(
            classify_mustadrak_narration_type(
                matn_original='قَالَ: قَالَ رَسُولُ اللهِ ﷺ: "يَقُولُ اللهُ ﷿: يَا ابْنَ آدَمَ تَفَرَّغْ لِعِبَادَتِي".',
                matn_clean=normalize_ar("قال قال رسول الله صلى الله عليه وسلم يقول الله عز وجل يا ابن ادم تفرغ لعبادتي"),
                sahabi_name="أَبِي هُرَيْرَةَ",
                has_isnad=True,
                chapter_ar="كتاب التفسير",
                verdict=v_silent,
            ),
            "qudsi",
        )
        self.assertEqual(
            classify_mustadrak_narration_type(
                matn_original="قَالَ: قَالَ رَسُولُ اللهِ ﷺ: يَقُولُ اللهُ ﷿ فِي امْرَأَةٍ وَرَجُلٍ: ﴿وَإِنْ خِفْتُمْ شِقَاقَ بَيْنِهِمَا﴾.",
                matn_clean=normalize_ar("قال قال رسول الله صلى الله عليه وسلم يقول الله عز وجل في امراة ورجل وان خفتم شقاق بينهما"),
                sahabi_name="عَبْدِ اللهِ بْنِ شَدَّادٍ",
                has_isnad=True,
                chapter_ar="كتاب الفضائل",
                verdict=v_silent,
            ),
            "marfu",
        )

    def test_mustadrak_1200_staged_output_certified(self) -> None:
        import json
        import re
        from pathlib import Path
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE, normalize_ar
        from scripts.pipeline.parsers.p_1200_mustadrak import MustadrakParser

        staged = Path("data/staged/13_1200_mustadrak.jsonl")
        dropped_path = Path("data/staged/13_1200_mustadrak_dropped.jsonl")
        self.assertTrue(staged.exists(), "Run book_gate_runner --book 1200 first")
        self.assertTrue(dropped_path.exists(), "Expected Mustadrak dropped quarantine file")

        rows = [json.loads(line) for line in staged.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped = [json.loads(line) for line in dropped_path.read_text(encoding="utf-8").splitlines() if line.strip()]

        self.assertGreaterEqual(len(rows), 7600)
        self.assertGreaterEqual(len(dropped), 900)

        by_num = {r["hadith_num"]: r for r in rows}
        dropped_by_num = {r["hadith_num"]: r for r in dropped}
        folded_to_parent: dict[str, str] = {}

        # Exact 100.0% numbering accountability across 1..9,060 minus ONLY the 1 verified printed gap (#6194)
        accounted: set[int] = set()
        seen_num_strs: set[str] = set()
        for r in rows + dropped:
            hstr = str(r["hadith_num"])
            self.assertNotIn(hstr, seen_num_strs, f"Duplicate hadith_num string: {hstr}")
            seen_num_strs.add(hstr)
            m = re.match(r"^(\d+)", hstr)
            self.assertIsNotNone(m, f"Non-numeric hadith_num: {hstr}")
            accounted.add(int(m.group(1)))
            for tk in r.get("internal_takhrij") or []:
                tk_num = str(tk.get("hadith_num", ""))
                folded_to_parent[tk_num] = hstr
                m2 = re.match(r"^(\d+)", tk_num)
                if m2:
                    accounted.add(int(m2.group(1)))

        missing = [n for n in range(1, 9061) if n not in accounted]
        self.assertEqual(missing, [6194], f"Expected ONLY printed gap #6194 missing, got: {missing[:15]}")

        # Key structural recoveries, disambiguations & forward/backward folding
        self.assertIn("2655", by_num)
        self.assertEqual(by_num["2655"]["narration_type"], "muallaq")
        self.assertIn("4577 (م)", by_num)
        self.assertIn("6879 (م)", by_num)
        self.assertEqual(folded_to_parent.get("265"), "266")
        self.assertEqual(folded_to_parent.get("302"), "303")
        self.assertIn("357", folded_to_parent)
        self.assertIn("6570", folded_to_parent)
        self.assertIn("8447", folded_to_parent)

        # Rescued false-drop traps (#4, #5, #436, #1001, #1946, #3125, #7380) & verified Sahihayn tags (#303, #563)
        for rescued_hn in ("4", "5", "436", "1001", "1946", "3125", "7380"):
            self.assertIn(rescued_hn, by_num, f"Expected rescued #{rescued_hn} in staged output")
            self.assertNotIn(rescued_hn, dropped_by_num)
        self.assertEqual(by_num["4"]["grade_tier"], "sahih")
        self.assertEqual(by_num["5"]["grade_tier"], "sahih")
        self.assertEqual(by_num["231"]["grade_tier"], "sahih")
        self.assertEqual(by_num["7380"]["grade_tier"], "mukhtalaf")
        self.assertEqual(by_num["1051"]["grade_tier"], "mukhtalaf")
        self.assertIn("[في مسلم]", by_num["303"]["grade_note_ar"])
        self.assertIn("[في مسلم]", by_num["563"]["grade_note_ar"])
        # Refuted Sahihayn mentions must NOT carry false Sahihayn tags
        for no_tag_hn in ("782", "2445"):
            for tag in ("[في الصحيحين]", "[في البخاري]", "[في مسلم]"):
                self.assertNotIn(tag, by_num[no_tag_hn]["grade_note_ar"])

        # Verified consensus-weak / severe drops in quarantine
        for dhn in ("2006", "3558", "4762", "6324", "6698", "7346"):
            self.assertIn(dhn, dropped_by_num, f"Expected severe/consensus-weak #{dhn} in dropped quarantine")
            self.assertEqual(dropped_by_num[dhn]["grade_tier"], "daif_consensus")

        # Sahabi precision, no over-chopping (#5859), rajaz poetry (#5597), and Qudsi precision (#54, #3697 vs #2687)
        self.assertIn("ابو هريره", normalize_ar(by_num["54"]["sahabi_name"]).replace("ابي", "ابو"))
        self.assertIn("معاويه بن حديج", normalize_ar(by_num["973"]["sahabi_name"]))
        self.assertIn("جابر", normalize_ar(by_num["2570"]["sahabi_name"]))
        self.assertIn("كبراء", normalize_ar(by_num["5859"]["matn_original"]))
        self.assertEqual(by_num["5597"]["narration_type"], "maqtu")
        self.assertEqual(by_num["54"]["narration_type"], "qudsi")
        self.assertEqual(by_num["3697"]["narration_type"], "qudsi")
        self.assertEqual(by_num["3917"]["narration_type"], "qudsi")
        self.assertEqual(by_num["2687"]["narration_type"], "marfu")

        # Global cleanliness invariants across ALL 7,712 staged Mustadrak rows
        non_maqtu_total = 0
        non_maqtu_with_sah = 0
        hakim_leak_re = re.compile(
            r"(?:هذا حديث صحيح|صحيح الاسناد ولم يخرجاه|صحيح علي شرط الشيخين|صحيح علي شرط البخاري|"
            r"صحيح علي شرط مسلم|هذه الاحاديث كلها صحيحه|قال الحاكم\s*:|وله شاهد صحيح)"
        )
        for r in rows:
            mo = r["matn_original"]
            mc = r["matn_clean"]
            self.assertNotEqual(r["grade_tier"], "daif_consensus")
            self.assertGreaterEqual(len(normalize_ar(mo).split()), 2, f"Empty matn in #{r['hadith_num']}")
            self.assertNotIn("<span", mo.lower())
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("* * *", mo)
            self.assertNotIn("﷽", mo)
            self.assertIsNone(re.search(r"\(\^[٠-٩0-9]+\)", mo), f"Caret marker leak in #{r['hadith_num']}")
            self.assertIsNone(ISNAD_LEAK_RE.search(mc[:120]), f"Isnad leak in #{r['hadith_num']}: {mc[:90]}")
            self.assertIsNone(hakim_leak_re.search(mc), f"Hakim verdict leak in #{r['hadith_num']}")
            self.assertIsNone(re.match(r"^[\uFD40-\uFD4F]", mo), f"Leading taraddi in #{r['hadith_num']}")
            if r["grade_tier"] == "mukhtalaf":
                self.assertTrue(r["grade_authenticated_by"].strip(), f"Empty auth on mukhtalaf #{r['hadith_num']}")
                self.assertGreaterEqual(len(r["grade_weakened_list"]), 1)
                self.assertLessEqual(len(r["grade_weakened_list"]), 3)
            if r["narration_type"] in ("marfu", "qudsi", "mawquf"):
                non_maqtu_total += 1
                if r["sahabi_name"].strip():
                    non_maqtu_with_sah += 1

        self.assertGreaterEqual(non_maqtu_with_sah / non_maqtu_total, 0.998)
        self.assertEqual(MustadrakParser.book_id, 1200)

    def test_ibn_khuzaymah_1446_parser_helpers_and_rules(self) -> None:
        from scripts.pipeline.parsers.p_1446_ibn_khuzaymah import (
            IbnKhuzaymahParser,
            classify_ibn_khuzaymah_verdict,
            classify_ik_narration_type,
            clean_ik_text,
            extract_ik_speaker_and_matn,
            separate_ik_author_commentary,
        )

        # 1. Text cleanup (page markers, footnote stars, stray leading diacritics)
        self.assertEqual(clean_ik_text("⦗١/١٢⦘ (*) َحديث شريف"), "حديث شريف")

        # 2. Author commentary separation & critical guards
        # Parenthetical '- قال أبو بكر: هو ابن أبي ساسان -' stripped IN PLACE without truncating Matn (#206/#595)
        main_p, rem_p, w_p, d_p = separate_ik_author_commentary(
            "ثنا محمد، عن عكرمة - قَالَ أَبُو بَكْرٍ: هُوَ ابْنُ أَبِي سَاسَانَ - عن ابن عباس قال: توضأ رسول الله ﷺ مرة مرة"
        )
        self.assertIn("توضأ رسول الله", main_p)
        self.assertEqual(rem_p, "")
        self.assertFalse(w_p)
        self.assertFalse(d_p)

        # Abu Bakr al-Siddiq (#2131) & narrator Abu Bakr ibn Abd al-Rahman (#2009) protected
        main_sid, rem_sid, _, _ = separate_ik_author_commentary(
            "عن أبي هريرة قال: قال رسول الله ﷺ: «من أصبح منكم اليوم صائما؟» فقال أبو بكر: أنا"
        )
        self.assertIn("فقال أبو بكر: أنا", main_sid)
        self.assertEqual(rem_sid, "")
        main_2009, rem_2009, _, _ = separate_ik_author_commentary(
            "أن معاوية أرسل إلى عائشة عبد الرحمن بن الحارث. قال أبو بكر: فذهبت مع أبي فسمعت عائشة تقول: «إن رسول الله ﷺ كان يدركه الصبح وهو جنب فيصوم»"
        )
        self.assertIn("يدركه الصبح", main_2009)
        self.assertEqual(rem_2009, "")

        # Ibn Khuzaymah's 'قال أبو بكر: أنا خائف / أنا أشك' IS separated & flagged as self-doubt (#2652/#2748)
        main_d, rem_d, w_d, d_d = separate_ik_author_commentary(
            "عن ابن عمر قال: رأيت رسول الله ﷺ يطوف بالبيت سبعا. قال أبو بكر: أنا خائف أن يكون فلان وهم في هذا الإسناد"
        )
        self.assertNotIn("أنا خائف", main_d)
        self.assertIn("أنا خائف", rem_d)
        self.assertFalse(w_d)
        self.assertTrue(d_d)

        # 'لم يسند هذا الخبر غير فلان' is NOT self-weakening (#14/#1440)
        _, rem_14, w_14, d_14 = separate_ik_author_commentary(
            "عن أنس عن النبي ﷺ قال: «السواك مطهرة للفم». قال أبو بكر: لم يسند هذا الخبر غير فلان"
        )
        self.assertIn("لم يسند", rem_14)
        self.assertFalse(w_14)
        self.assertFalse(d_14)

        # 3. Triple scholarly verdict matrix (Ibn Khuzaymah x Al-A'zami x Al-Albani)
        tier, auth, weaks, _, dr = classify_ibn_khuzaymah_verdict("")
        self.assertEqual(tier, "sahih")
        self.assertIn("ابن خزيمة", auth)
        self.assertEqual(weaks, [])
        self.assertEqual(dr, "")

        tier_res, _, _, _, _ = classify_ibn_khuzaymah_verdict("", bab_has_reservation=True)
        self.assertEqual(tier_res, "unknown")

        # Manuscript lacuna 'ساقط من الأصل' (#1910) must NOT trigger 'ساقط' severe weakness!
        tier_ms, _, _, _, dr_ms = classify_ibn_khuzaymah_verdict(
            "١٩١٠ - قال الأعظمي: هذا الحديث ساقط من الأصل واستدركته من المسند وإسناده صحيح"
        )
        self.assertEqual(tier_ms, "sahih")
        self.assertEqual(dr_ms, "")

        # Matn rescue (#200/#2247) beats weak isnad
        tier_r1, _, _, _, _ = classify_ibn_khuzaymah_verdict(
            "٢٠٠ - قال الألباني: إسناده ضعيف لجهالة راويه لكنه قد توبع فالحديث صحيح"
        )
        self.assertEqual(tier_r1, "sahih")
        tier_r2, _, _, _, _ = classify_ibn_khuzaymah_verdict(
            "٢٢٤٧ - قال الأعظمي: إسناده ضعيف جدا والمتن صحيح"
        )
        self.assertEqual(tier_r2, "sahih")

        # Negated rescue ('شاهد قاصر') must NOT rescue to sahih
        tier_neg, auth_neg, weaks_neg, _, _ = classify_ibn_khuzaymah_verdict(
            "٢٩ - قال الأعظمي: إسناده ضعيف قال في التقريب: عياض مجهول، لكن له شاهد قاصر"
        )
        self.assertEqual(tier_neg, "mukhtalaf")
        self.assertTrue(auth_neg)
        self.assertTrue(1 <= len(weaks_neg) <= 3)

        # 'ورجاله موثقون' (#1686) -> hasan
        tier_1686, _, _, _, _ = classify_ibn_khuzaymah_verdict(
            "١٦٨٦ - قال الأعظمي: قال الهيثمي في المجمع ٢ / ٣٥: رواه الطبراني في الكبير ورجاله موثقون",
            bab_has_reservation=True,
        )
        self.assertEqual(tier_1686, "hasan")

        # Mukhtalaf vs Consensus Drop
        tier_mk, auth_mk, weaks_mk, _, _ = classify_ibn_khuzaymah_verdict(
            "١٠١ - أخرجه ابن حبان والحاكم وقال الذهبي: على شرطهما قال الألباني: لكن ابن أبي هلال كان اختلط"
        )
        self.assertEqual(tier_mk, "mukhtalaf")
        self.assertIn("ابن حبان", auth_mk)
        self.assertIn("الألباني (ت خزيمة)", weaks_mk)

        tier_dr1, _, _, _, dr1 = classify_ibn_khuzaymah_verdict(
            "١٢٢ - قال الأعظمي: إسناده ضعيف ينفرد به خارجة بن مصعب وهو متروك"
        )
        self.assertEqual(tier_dr1, "daif_consensus")
        self.assertIn("severe_weak", dr1)

        tier_dr2, _, _, _, dr2 = classify_ibn_khuzaymah_verdict(
            "١٨٦١ - قال الأعظمي: إسناده ضعيف قدامة بن وبرة مجهول",
            bab_has_reservation=True,
        )
        self.assertEqual(tier_dr2, "daif_consensus")
        self.assertEqual(dr2, "ibn_khuzaymah_doubt_plus_editor_weak")

        # 4. Forward Isnad Walker precision (co-narrators, Tahwil, dash gloss, 'أنا علي', no mid-word 'نهانا'/'أعرسنا' chop)
        sp1, m1, mu1, ba1 = extract_ik_speaker_and_matn(
            "ثنا مُحَمَّدُ بْنُ بَشَّارٍ، وَأَبُو مُوسَى قَالَا: حَدَّثَنَا عَبْدُ الرَّحْمَنِ، ثنا شُعْبَةُ - وَهَذَا لَفْظُ حَدِيثِ بُنْدَارٍ - عَنْ أَبِي هُرَيْرَةَ قَالَ: «نَهَانَا رَسُولُ اللَّهِ ﷺ أَنْ نَسْتَقْبِلَ الْقِبْلَةَ بِبَوْلٍ»"
        )
        self.assertIn("أَبِي هُرَيْرَةَ", sp1)
        self.assertIn("نَهَانَا رَسُولُ اللَّهِ", m1)
        self.assertFalse(mu1)
        self.assertFalse(ba1)

        sp2, m2, _, ba2 = extract_ik_speaker_and_matn(
            "نا مُحَمَّدُ بْنُ بَشَّارٍ، حَدَّثَنِي يَحْيَى بْنُ سَعِيدٍ، عَنْ أَبِي هُرَيْرَةَ قَالَ: أَعْرَسْنَا مَعَ رَسُولِ اللَّهِ ﷺ فَلَمْ نَسْتَيْقِظْ حَتَّى طَلَعَتِ الشَّمْسُ"
        )
        self.assertIn("أَبِي هُرَيْرَةَ", sp2)
        self.assertIn("أَعْرَسْنَا مَعَ رَسُولِ اللَّهِ", m2)
        self.assertFalse(ba2)

        sp3, m3, _, ba3 = extract_ik_speaker_and_matn(
            "ثنا عُبَيْدُ اللَّهِ بْنُ مُوسَى، أنا عَلِيُّ بْنُ صَالِحٍ، عَنْ عَاصِمٍ، عَنْ زِرٍّ، عَنْ عَبْدِ اللَّهِ قَالَ: كَانَ رَسُولُ اللَّهِ ﷺ يُصَلِّي"
        )
        self.assertIn("عَبْدِ اللَّهِ", sp3)
        self.assertTrue(m3.startswith("قَالَ:"))
        self.assertFalse(ba3)

        # Bare Prophet stub without Matn words -> is_bare=True (#812/#1977)
        _, _, _, ba4 = extract_ik_speaker_and_matn(
            "وَحَدَّثَنَا مُحَمَّدُ بْنُ يَحْيَى، نا جَعْفَرُ بْنُ عَوْنٍ، عَنْ عَطَاءِ بْنِ يَسَارٍ قَالَ: قَالَ رَسُولُ اللَّهِ ﷺ"
        )
        self.assertTrue(ba4)

        # 5. Narration type classification (Qudsi precision vs Quranic verse)
        self.assertEqual(
            classify_ik_narration_type(
                matn_orig='قَالَ: قَالَ رَسُولُ اللَّهِ ﷺ: " قَالَ اللَّهُ: كُلُّ عَمَلِ ابْنِ آدَمَ لَهُ إِلَّا الصِّيَامَ "',
                matn_norm="قال قال رسول الله صلي الله عليه وسلم قال الله كل عمل ابن ادم له الا الصيام",
                sahabi_name="أَبِي هُرَيْرَةَ",
                is_muallaq=False,
            ),
            "qudsi",
        )
        self.assertEqual(
            classify_ik_narration_type(
                matn_orig="قَالَ رَسُولُ اللَّهِ ﷺ طَافَ بِالْبَيْتِ، وَقَالَ اللَّهُ: ﴿وَلْيَطَّوَّفُوا بِالْبَيْتِ الْعَتِيقِ﴾",
                matn_norm="قال رسول الله صلي الله عليه وسلم طاف بالبيت وقال الله وليطوفوا بالبيت العتيق",
                sahabi_name="ابْنِ عَبَّاسٍ",
                is_muallaq=False,
            ),
            "marfu",
        )
        self.assertEqual(IbnKhuzaymahParser.book_id, 1446)

    def test_ibn_khuzaymah_1446_staged_output_certified(self) -> None:
        import json
        import re
        from pathlib import Path
        from scripts.pipeline.common_arabic import ISNAD_LEAK_RE
        from scripts.pipeline.parsers.p_1446_ibn_khuzaymah import IbnKhuzaymahParser

        staged_path = Path("data/staged/14_1446_ibn_khuzaymah.jsonl")
        dropped_path = Path("data/staged/14_1446_ibn_khuzaymah_dropped.jsonl")
        self.assertTrue(staged_path.exists(), "Staged Ibn Khuzaymah JSONL must exist")
        self.assertTrue(dropped_path.exists(), "Dropped Ibn Khuzaymah JSONL must exist")

        rows = [json.loads(line) for line in staged_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        dropped = [json.loads(line) for line in dropped_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertGreaterEqual(len(rows), 2850)
        self.assertGreaterEqual(len(dropped), 65)

        by_num = {r["hadith_num"]: r for r in rows}
        dropped_by_num = {r["hadith_num"]: r for r in dropped}
        self.assertEqual(len(by_num), len(rows), "Duplicate hadith_num found in staged Ibn Khuzaymah")

        # 100% numbering accountability across 1..3079 minus ONLY the 6 verified print/blank gaps
        accounted: set[int] = set()
        for r in rows + dropped:
            if r["hadith_num_int"] is not None:
                accounted.add(int(r["hadith_num_int"]))
            for tk in r.get("internal_takhrij") or []:
                m = re.match(r"^(\d+)", str(tk.get("hadith_num") or ""))
                if m:
                    accounted.add(int(m.group(1)))
        missing_nums = sorted(set(range(1, 3080)) - accounted)
        self.assertEqual(missing_nums, [739, 1068, 2476, 2661, 2685, 2983])

        # Key structural recoveries & duplicate #1693 disambiguation
        all_hnums = (
            set(by_num)
            | set(dropped_by_num)
            | {str(tk.get("hadith_num")) for r in rows for tk in (r.get("internal_takhrij") or [])}
        )
        self.assertIn("1693", all_hnums)
        self.assertIn("1693/2", all_hnums)
        for rec_hn in (540, 567, 824, 2025, 2099, 2107, 2209, 2264, 2388, 2402, 2497, 2855, 2861, 2864):
            self.assertIn(rec_hn, accounted, f"Missing recovered Ibn Khuzaymah hadith #{rec_hn}")

        # Rescues, manuscript-drop guard & regression checks
        for keep_hn in ("14", "200", "1214", "1440", "1910", "2247"):
            self.assertNotIn(keep_hn, dropped_by_num, f"False drop detected on #{keep_hn}")
        self.assertEqual(by_num["1686"]["grade_tier"], "hasan")
        self.assertEqual(by_num["1730"]["grade_tier"], "mukhtalaf")
        self.assertIn("فَقَالَ أَبُو بَكْرٍ: أَنَا", by_num["2131"]["matn_original"])
        self.assertIn("يُدْرِكُهُ الصُّبْحُ", by_num["2009"]["matn_original"])
        self.assertIn("نَهَانَا رَسُولُ اللَّهِ", by_num["58"]["matn_original"])
        self.assertIn("نَتَوَضَّأُ", by_num["120"]["matn_original"])
        self.assertIn("صَلَّيْنَا خَلْفَ", by_num["593"]["matn_original"])
        self.assertIn("أَعْرَسْنَا مَعَ", by_num["988"]["matn_original"])

        # Qudsi precision: all 9 authentic Qudsis tagged & Quranic citations (#500, #1502, #2740) NOT false Qudsis
        qudsi_nums = sorted(r["hadith_num"] for r in rows if r["narration_type"] == "qudsi")
        self.assertEqual(qudsi_nums, ["1896", "1897", "1898", "2062", "2479", "2482", "2840", "502", "938"])
        for non_q in ("500", "1502", "2740"):
            self.assertEqual(by_num[non_q]["narration_type"], "marfu", f"False qudsi on #{non_q}")

        # Global cleanliness invariants across ALL 2,886 staged Ibn Khuzaymah rows
        non_maqtu_total = 0
        non_maqtu_with_sah = 0
        for r in rows:
            mo = r["matn_original"]
            mc = r["matn_clean"]
            self.assertNotEqual(r["grade_tier"], "daif_consensus")
            self.assertGreaterEqual(len(normalize_ar(mo).split()), 2, f"Empty matn in #{r['hadith_num']}")
            self.assertNotIn("<span", mo.lower())
            self.assertNotIn("<s0>", mo.lower())
            self.assertNotIn("&quot;", mo)
            self.assertNotIn("⦗", mo)
            self.assertNotIn("⦘", mo)
            self.assertNotIn("(*)", mo)
            self.assertNotIn("_____", mo)
            self.assertNotIn("قال الأعظمي", mo)
            self.assertNotIn("قال الألباني", mo)
            self.assertIsNone(ISNAD_LEAK_RE.search(mc[:140]), f"Isnad leak in #{r['hadith_num']}: {mc[:100]}")
            if r["grade_tier"] == "mukhtalaf":
                self.assertTrue(r["grade_authenticated_by"].strip(), f"Empty auth on mukhtalaf #{r['hadith_num']}")
                self.assertTrue(1 <= len(r["grade_weakened_list"]) <= 3, f"Bad weakeners on #{r['hadith_num']}")
            if r["narration_type"] in ("marfu", "qudsi", "mawquf"):
                non_maqtu_total += 1
                if r["sahabi_name"].strip():
                    non_maqtu_with_sah += 1

        self.assertGreaterEqual(non_maqtu_with_sah / non_maqtu_total, 0.995)
        self.assertEqual(IbnKhuzaymahParser.book_id, 1446)

    def test_b0_kinship_sahabi_resolver_rules_and_staged_gate(self) -> None:
        import json
        from scripts.pipeline.common_models import STAGED_DIR
        from scripts.pipeline.resolve_kinship_sahabi import (
            is_bare_kinship,
            resolve_from_canonical_or_patronymic,
        )

        # 1. Unit rules for bare-kinship detection & canonical/patronymic resolution
        self.assertTrue(is_bare_kinship("أَبِيهِ"))
        self.assertTrue(is_bare_kinship("جَدِّهِ"))
        self.assertTrue(is_bare_kinship("عَمِّهِ"))
        self.assertTrue(is_bare_kinship("أُمِّهَا"))
        self.assertFalse(is_bare_kinship("عبد الله بن عمر"))
        self.assertFalse(is_bare_kinship("والد معتمر"))

        name, method = resolve_from_canonical_or_patronymic("عمرو بن شعيب", "ابيه عن جده")
        self.assertEqual(name, "عبد الله بن عمرو بن العاص")
        self.assertEqual(method, "canonical")

        name, method = resolve_from_canonical_or_patronymic("عباد بن تميم", "عمه")
        self.assertEqual(name, "عبد الله بن زيد بن عاصم المازني")
        self.assertEqual(method, "canonical")

        name, method = resolve_from_canonical_or_patronymic("سعيد بن المسيب", "ابيه عن جده")
        self.assertEqual(name, "حزن بن أبي وهب")
        self.assertEqual(method, "canonical")

        name, method = resolve_from_canonical_or_patronymic("ابان بن عثمان بن عفان", "ابيه")
        self.assertEqual(name, "عثمان بن عفان")
        self.assertEqual(method, "patronymic")

        name, method = resolve_from_canonical_or_patronymic("عبد الله بن ابي قتاده", "ابيه")
        self.assertEqual(name, "أبو قتادة الأنصاري")
        self.assertEqual(method, "canonical")

        # 2. Staged corpus B0 Sign-Off Gate: total remaining bare-kinship across all 14 books < 350
        main_files = sorted(
            p for p in STAGED_DIR.glob("*.jsonl") if not p.name.endswith("_dropped.jsonl")
        )
        self.assertEqual(len(main_files), 14)
        remaining_bare = 0
        bukhari_765_sah = ""
        for mf in main_files:
            with mf.open(encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    r = json.loads(line)
                    if is_bare_kinship(r.get("sahabi_name") or ""):
                        remaining_bare += 1
                    if r.get("book_id") == 1681 and r.get("hadith_num") == "765":
                        bukhari_765_sah = r.get("sahabi_name") or ""
        self.assertLess(remaining_bare, 350, f"Too many bare kinship sahabi remaining: {remaining_bare}")
        self.assertIn("جبير", normalize_ar(bukhari_765_sah), f"Bukhari #765 spillover regression: {bukhari_765_sah}")

    def test_b1_unified_schema_contract_and_preflight_gate(self) -> None:
        from dataclasses import fields
        import json
        import sqlite3
        from scripts.pipeline.common_models import (
            BOOK_REPORTS_DIR,
            CONTEXT_DIR,
            DATA_DIR,
            DroppedHadithRow,
            FinalHadithRow,
            OtherSourceCitation,
            STAGE_B_DIR,
            SUNNAH_DB_SCHEMA_DDL,
            WORKSPACE_ROOT,
            init_sunnah_db_schema,
        )

        # 1. Stage B checkpoint path & .gitignore contract
        self.assertEqual(STAGE_B_DIR, DATA_DIR / "stage_b")
        gitignore_txt = (WORKSPACE_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("data/stage_b/", gitignore_txt)
        self.assertIn("data/*.db.building", gitignore_txt)

        # 2. DDL synchronization between common_models.py & docs/04_ARCHITECTURE_AND_SCHEMA.md
        schema_doc = (CONTEXT_DIR / "04_ARCHITECTURE_AND_SCHEMA.md").read_text(encoding="utf-8")
        for tbl in (
            "CREATE TABLE books",
            "CREATE TABLE hadiths",
            "CREATE VIRTUAL TABLE hadiths_fts",
            "CREATE TABLE dropped_hadiths",
            "CREATE TABLE dorar_cache",
            "CREATE TABLE build_metadata",
            "citation_count",
            "cluster_id",
            "rescued_into_hadith_id",
        ):
            self.assertIn(tbl, SUNNAH_DB_SCHEMA_DDL)
            self.assertIn(tbl, schema_doc)

        # 3. Apply Unified DDL to :memory: SQLite and verify exact column parity with Python dataclasses
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        init_sunnah_db_schema(conn)

        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        for req_tbl in ("books", "hadiths", "hadiths_fts", "dropped_hadiths", "dorar_cache", "build_metadata"):
            self.assertIn(req_tbl, tables)

        books_cols = {r["name"] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
        self.assertIn("citation_count", books_cols)
        self.assertIn("hadith_count", books_cols)

        hadiths_cols = {r["name"] for r in conn.execute("PRAGMA table_info(hadiths)").fetchall()}
        final_model_cols = {
            ("ziyadat_json" if f.name == "ziyadat" else f.name) for f in fields(FinalHadithRow)
        } | {"id"}
        self.assertEqual(hadiths_cols, final_model_cols)

        dropped_cols = {r["name"] for r in conn.execute("PRAGMA table_info(dropped_hadiths)").fetchall()}
        dropped_model_cols = (
            {f.name for f in fields(DroppedHadithRow)} - {"rescued_by_matn_hash"}
        ) | {"id"}
        self.assertEqual(dropped_cols, dropped_model_cols)

        # 4. Dataclass JSONL round-trip parity (B2 -> B3 -> B4 bridge)
        cit = OtherSourceCitation(
            book_name="صحيح مسلم",
            book_id=1727,
            vol="1",
            page_num=418,
            hadith_num="597",
            grade_short="صحيح",
            relation="مختصر",
        )
        self.assertEqual(cit.relation, "مختصر")

        kept_row = FinalHadithRow(
            book_id=1681,
            hadith_num="843",
            hadith_num_int=843,
            vol="1",
            page_num=168,
            chapter_ar="كتاب الأذان > باب الذكر بعد الصلاة",
            chapter_clean="كتاب الاذان باب الذكر بعد الصلاه",
            sahabi_name="أَبِي هُرَيْرَةَ",
            sahabi_clean="ابي هريره",
            matn_original="تسبحون وتحمدون وتكبرون خلف كل صلاة ثلاثا وثلاثين",
            matn_clean="تسبحون وتحمدون وتكبرون خلف كل صلاه ثلاثا وثلاثين",
            matn_word_count=8,
            matn_hash="abc123",
            grade_tier="sahih",
            grade_authenticated_by="البخاري",
            grade_weakened_by="",
            grade_note_ar="صحيح مسند",
            narration_type="marfu",
            takhrij_other_sources=[{"book_id": 1727, "hadith_num": "595", "relation": "مطابق"}],
            ziyadat=[],
            cluster_id="gc_00001",
        )
        self.assertEqual(FinalHadithRow.from_dict(json.loads(json.dumps(kept_row.to_dict()))), kept_row)

        drop_row = DroppedHadithRow(
            book_id=25794,
            hadith_num="519",
            hadith_num_int=519,
            vol="1",
            page_num=500,
            chapter_ar="مسند عمر",
            sahabi_name="عمر",
            matn_original="كلمةمحجورةفريدة متن ضعيف متفق عليه",
            matn_clean="كلمهمحجورهفريده متن ضعيف متفق عليه",
            matn_hash="drop999",
            narration_type="marfu",
            drop_reason="explicit_weak",
            grade_note_ar="إسناده ضعيف",
            raw_footnote="إسناده ضعيف",
            rescue_checked=1,
            rescued_into_hadith_id=None,
            rescued_by_matn_hash=None,
        )
        self.assertEqual(DroppedHadithRow.from_dict(json.loads(json.dumps(drop_row.to_dict()))), drop_row)

        # 5. Live FTS5 isolation & 04_ENGINE_MCP_AND_CLI_SPEC.md main SELECT query compatibility
        conn.execute(
            "INSERT INTO books(book_id, slug, tier, authority_weight, name_ar, edition_ar, hadith_count, citation_count) "
            "VALUES (1681, 'bukhari', 1, 100, 'صحيح البخاري', 'السلطانية', 1, 2)"
        )
        conn.execute(
            "INSERT INTO books(book_id, slug, tier, authority_weight, name_ar, edition_ar, hadith_count, citation_count) "
            "VALUES (25794, 'ahmad', 1, 80, 'مسند أحمد', 'الرسالة', 0, 0)"
        )
        conn.execute(
            """INSERT INTO hadiths (
                book_id, hadith_num, hadith_num_int, vol, page_num, chapter_ar, chapter_clean,
                sahabi_name, sahabi_clean, matn_original, matn_clean, matn_word_count, matn_hash,
                grade_tier, grade_authenticated_by, grade_weakened_by, grade_note_ar,
                narration_type, takhrij_other_sources, ziyadat_json, cluster_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                kept_row.book_id, kept_row.hadith_num, kept_row.hadith_num_int, kept_row.vol,
                kept_row.page_num, kept_row.chapter_ar, kept_row.chapter_clean,
                kept_row.sahabi_name, kept_row.sahabi_clean, kept_row.matn_original,
                kept_row.matn_clean, kept_row.matn_word_count, kept_row.matn_hash,
                kept_row.grade_tier, kept_row.grade_authenticated_by, kept_row.grade_weakened_by,
                kept_row.grade_note_ar, kept_row.narration_type,
                json.dumps(kept_row.takhrij_other_sources, ensure_ascii=False),
                json.dumps(kept_row.ziyadat, ensure_ascii=False),
                kept_row.cluster_id,
            ),
        )
        conn.execute(
            """INSERT INTO dropped_hadiths (
                book_id, hadith_num, hadith_num_int, vol, page_num, chapter_ar, sahabi_name,
                matn_original, matn_clean, matn_hash, narration_type, drop_reason,
                grade_note_ar, raw_footnote, rescue_checked, rescued_into_hadith_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                drop_row.book_id, drop_row.hadith_num, drop_row.hadith_num_int, drop_row.vol,
                drop_row.page_num, drop_row.chapter_ar, drop_row.sahabi_name,
                drop_row.matn_original, drop_row.matn_clean, drop_row.matn_hash,
                drop_row.narration_type, drop_row.drop_reason, drop_row.grade_note_ar,
                drop_row.raw_footnote, drop_row.rescue_checked, drop_row.rescued_into_hadith_id,
            ),
        )
        conn.execute("INSERT INTO hadiths_fts(hadiths_fts) VALUES('rebuild');")
        conn.execute("INSERT INTO hadiths_fts(hadiths_fts) VALUES('optimize');")

        cli_sql = """
            WITH fts_matches AS (
                SELECT rowid AS hadith_id, bm25(hadiths_fts, 10.0, 2.0, 1.0) AS bm25_score
                FROM hadiths_fts
                WHERE hadiths_fts MATCH :fts_query
            )
            SELECT
                h.id AS hadith_id, h.book_id, b.name_ar AS book_name, b.edition_ar, b.tier,
                h.vol, h.page_num, h.hadith_num, h.chapter_ar, h.sahabi_name, h.matn_original,
                h.grade_tier, h.grade_authenticated_by, h.grade_weakened_by, h.grade_note_ar,
                h.narration_type, h.takhrij_other_sources, h.ziyadat_json, h.cluster_id,
                m.bm25_score
            FROM fts_matches m
            JOIN hadiths h ON h.id = m.hadith_id
            JOIN books b   ON b.book_id = h.book_id
            WHERE b.tier IN (1, 2, 3)
              AND (
                  h.narration_type IN ('marfu', 'qudsi', 'muallaq')
                  OR (:include_mawquf = 1 AND h.narration_type = 'mawquf')
                  OR (:include_maqtu = 1  AND h.narration_type = 'maqtu')
              )
            ORDER BY b.tier ASC, m.bm25_score ASC
            LIMIT :limit OFFSET :offset;
        """
        hits = conn.execute(
            cli_sql,
            {"fts_query": "تسبحون", "include_mawquf": 0, "include_maqtu": 0, "limit": 10, "offset": 0},
        ).fetchall()
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["hadith_num"], "843")
        self.assertEqual(hits[0]["cluster_id"], "gc_00001")

        # Quarantined dropped_hadiths MUST be completely invisible to hadiths_fts!
        quarantine_hits = conn.execute(
            cli_sql,
            {"fts_query": "كلمهمحجورهفريده", "include_mawquf": 1, "include_maqtu": 1, "limit": 10, "offset": 0},
        ).fetchall()
        self.assertEqual(quarantine_hits, [])
        conn.close()

        # 6. Preflight report generated and ready for B2
        preflight_md = (BOOK_REPORTS_DIR / "15a_stage_b_preflight.md").read_text(encoding="utf-8")
        self.assertIn("✅ READY FOR B2", preflight_md)
        self.assertIn("GLOBAL_SHINGLE_MAX_DF = 600", preflight_md)

    def test_b2_global_grading_rules_and_decisions(self) -> None:
        from scripts.pipeline.common_arabic import compute_matn_hash, normalize_ar
        from scripts.pipeline.global_grading import (
            classify_dropped_verdict_scope,
            rank_and_cap_weakeners,
            run_global_grading_on_records,
            sahabi_compatible,
        )

        def _rec(
            bid: int,
            bname: str,
            tier: int,
            weight: int,
            hnum: str,
            matn: str,
            *,
            sahabi: str = "أَبِي هُرَيْرَةَ",
            grade: str = "sahih",
            auth: str = "",
            weaks: list[str] | None = None,
            note: str = "",
            ntype: str = "marfu",
            is_ao: bool = False,
            drop_reason: str = "",
        ) -> dict:
            mc = normalize_ar(matn)
            return {
                "book_id": bid,
                "book_name": bname,
                "tier": tier,
                "authority_weight": weight,
                "hadith_num": hnum,
                "hadith_num_int": int(hnum) if hnum.isdigit() else None,
                "vol": "1",
                "page_num": 10,
                "chapter_ar": "كتاب العلم",
                "sahabi_name": sahabi,
                "matn_original": matn,
                "matn_clean": mc,
                "matn_word_count": len(mc.split()),
                "matn_hash": compute_matn_hash(mc),
                "grade_tier": grade,
                "grade_authenticated_by": auth,
                "grade_weakened_list": list(weaks or []),
                "grade_note_ar": note,
                "narration_type": ntype,
                "is_ahmad_only_in_majma": is_ao,
                "internal_takhrij": [],
                "local_cluster_id": None,
                "drop_reason": drop_reason,
                "raw_footnote": "",
            }

        # 1. Sahabi compatibility & namesake precision
        self.assertTrue(sahabi_compatible("أَبِي هُرَيْرَةَ", "أبو هريرة"))
        self.assertTrue(sahabi_compatible("عَبْدِ اللَّهِ بْنِ عُمَرَ", "ابن عمر"))
        self.assertFalse(sahabi_compatible("عَبْدِ اللَّهِ بْنِ عُمَرَ", "عَبْدِ اللَّهِ بْنِ عَمْرٍو"))
        self.assertFalse(sahabi_compatible("عَبْدِ اللَّهِ بْنِ عُمَرَ", "عُمَرَ بْنِ الْخَطَّابِ"))
        self.assertFalse(sahabi_compatible("جَابِرِ بْنِ عَبْدِ اللَّهِ", "جَابِرِ بْنِ سَمُرَةَ"))

        # 2. Weakener scholar priority ladder & cap <= 3
        ranked = rank_and_cap_weakeners(
            ["حسين سليم أسد", "الهيثمي", "الألباني", "الذهبي", "شعيب الأرنؤوط", "شعيب الأرنؤوط في أحمد"]
        )
        self.assertEqual(len(ranked), 3)
        self.assertIn("الذهبي", ranked[0])
        self.assertIn("الأرنؤوط", ranked[1])
        self.assertIn("الألباني", ranked[2])

        # 3. Chain-only vs Hadith-level vs Explicit Mawdu verdict scope classifier
        self.assertEqual(
            classify_dropped_verdict_scope({"book_id": 25794, "grade_note_ar": "إسناده ضعيف لجهالة راو", "drop_reason": "explicit_weak:اسناده ضعيف"}),
            (False, False),
        )
        self.assertEqual(
            classify_dropped_verdict_scope({"book_id": 1200, "grade_note_ar": "حديث منكر لا يصح عن النبي", "drop_reason": "critic_weak:منكر"}),
            (True, False),
        )
        self.assertEqual(
            classify_dropped_verdict_scope({"book_id": 1200, "grade_note_ar": "هذا حديث موضوع باطل لا أصل له", "drop_reason": "explicit_weak:موضوع"}),
            (True, True),
        )

        # 4. End-to-end synthetic verification of Decisions #2, #3, #4, #5 + Chain-vs-Matn Guards
        m_sahihayn = "إنما الأعمال بالنيات وإنما لكل امرئ ما نوى فمن كانت هجرته إلى الله ورسوله"
        m_ao_kept = "من سلك طريقا يلتمس فيه علما سهل الله له به طريقا إلى الجنة يوم القيامة"
        m_ao_drop = "المؤمنون في الدنيا على ثلاثة أجزاء جزء يعبد الله وحده لا يشرك به شيئا"
        m_ao_unm = "تفرد الهيثمي بذكر هذه العبارة المختصرة الفريدة غير الموجودة بلفظها في المسند"
        m_sunan_clean = "مفتاح الصلاة الطهور وتحريمها التكبير وتحليلها التسليم في كل صلاة مكتوبة"
        m_mawquf = "ما كنا نقيل ولا نتغدى إلا بعد صلاة الجمعة في عهد رسول الله"
        m_chain_weak = "نهى عن حلق المرأة رأسها في الحج والعمرة بلفظ خاص مشهور"
        m_mawdu = "اطلبوا العلم ولو بالصين فإن طلب العلم فريضة موضوعة مختلقة باطلة"

        kept_in = [
            # Decision #3: Sahihayn Immunity
            _rec(1681, "صحيح البخاري", 1, 100, "1", m_sahihayn, sahabi="عمر بن الخطاب", grade="sahih", auth="البخاري"),
            _rec(61, "مجمع الزوائد", 2, 70, "10", m_sahihayn, sahabi="عمر بن الخطاب", grade="mukhtalaf", auth="الهيثمي", weaks=["الهيثمي (من ضعفه)"]),
            # Decision #5: is_ahmad_only_in_majma (fold, rescue, unmatched)
            _rec(25794, "مسند أحمد", 1, 80, "100", m_ao_kept, grade="sahih", auth="شعيب الأرنؤوط"),
            _rec(61, "مجمع الزوائد", 2, 70, "20", m_ao_kept, grade="sahih", auth="الهيثمي", note="رجاله رجال الصحيح", is_ao=True),
            _rec(61, "مجمع الزوائد", 2, 70, "21", m_ao_drop, grade="hasan", auth="الهيثمي", note="إسناده حسن", is_ao=True),
            _rec(61, "مجمع الزوائد", 2, 70, "22", m_ao_unm, grade="hasan", auth="الهيثمي", is_ao=True),
            # User-approved B2.4 guard: clean Tier-1 Sunan MUST NOT downgrade from Mustadrak Dar-al-Minhaj or Tabarani chain-only drop!
            _rec(1363, "جامع الترمذي", 1, 90, "3", m_sunan_clean, sahabi="علي بن أبي طالب", grade="sahih", auth="شعيب الأرنؤوط، الترمذي"),
            _rec(1200, "المستدرك", 3, 60, "50", m_sunan_clean, sahabi="علي بن أبي طالب", grade="mukhtalaf", auth="الحاكم", weaks=["دار المنهاج"], note="إسناده ضعيف"),
            # Decision #4 + B2.5: unknown marfu inherits from marfu (NOT from mawquf!)
            _rec(829, "سنن النسائي", 1, 88, "5", m_sahihayn, sahabi="عمر بن الخطاب", grade="unknown"),
            _rec(1681, "صحيح البخاري", 1, 100, "939", m_mawquf, sahabi="سهل بن سعد", grade="sahih", auth="البخاري", ntype="marfu"),
            _rec(829, "سنن النسائي", 1, 88, "6", m_mawquf, sahabi="سهل بن سعد", grade="unknown", ntype="mawquf"),
            # B2.5 Chain-vs-Matn Safety Guard: chain-weak stays unknown w/ warning; explicit mawdu quarantined!
            _rec(829, "سنن النسائي", 1, 88, "7", m_chain_weak, sahabi="علي بن أبي طالب", grade="unknown"),
            _rec(22804, "المطالب العالية", 2, 65, "8", m_mawdu, sahabi="أنس بن مالك", grade="unknown"),
        ]
        dropped_in = [
            _rec(25794, "مسند أحمد", 1, 80, "11050", m_ao_drop, grade="daif_consensus", note="إسناده ضعيف", drop_reason="explicit_weak:اسناده ضعيف"),
            _rec(61, "مجمع الزوائد", 2, 70, "900", m_sunan_clean, sahabi="علي بن أبي طالب", grade="daif_consensus", note="رواه الطبراني وفيه فلان ضعيف", drop_reason="explicit_weak:ضعيف"),
            _rec(25794, "مسند أحمد", 1, 80, "22061", m_chain_weak, sahabi="علي بن أبي طالب", grade="daif_consensus", note="إسناده ضعيف لانقطاعه", drop_reason="explicit_weak:اسناده ضعيف"),
            _rec(1200, "المستدرك", 3, 60, "9999", m_mawdu, sahabi="أنس بن مالك", grade="daif_consensus", note="حديث موضوع باطل لا أصل له", drop_reason="explicit_weak:موضوع"),
        ]

        res = run_global_grading_on_records(kept_in, dropped_in)
        by_bh = {(r["book_id"], r["hadith_num"]): r for r in res.graded}

        # Check Sahihayn Immunity (Decision #3)
        self.assertEqual(by_bh[(1681, "1")]["grade_tier"], "sahih")
        self.assertEqual(by_bh[(61, "10")]["grade_tier"], "sahih")
        self.assertEqual(by_bh[(61, "10")]["grade_weakened_list"], [])

        # Check is_ahmad_only_in_majma (Decision #5)
        self.assertEqual(by_bh[(61, "20")]["b2_fold_into_target"]["hadith_num"], "100")
        self.assertEqual(by_bh[(61, "21")]["grade_tier"], "mukhtalaf")
        self.assertIn("الهيثمي", by_bh[(61, "21")]["grade_authenticated_by"])
        self.assertTrue(any("الأرنؤوط" in w for w in by_bh[(61, "21")]["grade_weakened_list"]))
        self.assertIn((61, "22"), by_bh)  # Unmatched preserved!

        # Check User-Approved B2.4 guard: Tirmidhi #3 stays sahih (NOT downgraded by Dar-al-Minhaj or Tabarani chain drop!)
        self.assertEqual(by_bh[(1363, "3")]["grade_tier"], "sahih")

        # Check B2.5 inheritance & Decision #4 narration-class barrier
        self.assertEqual(by_bh[(829, "5")]["grade_tier"], "sahih")
        self.assertEqual(by_bh[(829, "6")]["grade_tier"], "unknown")  # mawquf did NOT inherit from marfu!

        # Check B2.5 Chain-vs-Matn Safety Guard
        self.assertIn((829, "7"), by_bh)
        self.assertEqual(by_bh[(829, "7")]["grade_tier"], "unknown")
        self.assertIn("تنبيه", by_bh[(829, "7")]["grade_note_ar"])
        self.assertNotIn((22804, "8"), by_bh)  # Explicit mawdu moved to quarantine!
        self.assertTrue(any(q.book_id == 22804 and q.hadith_num == "8" and "inherited_mawdu_matn" in q.drop_reason for q in res.quarantine))

        # Check Quarantine Matn Rescue marked rescued_by_matn_hash on Ahmad #11050 and Majma #900
        q_by_bh = {(q.book_id, q.hadith_num): q for q in res.quarantine}
        self.assertIsNotNone(q_by_bh[(25794, "11050")].rescued_by_matn_hash)
        self.assertIsNotNone(q_by_bh[(61, "900")].rescued_by_matn_hash)

    def test_b2_checkpoints_certified(self) -> None:
        import json
        from scripts.pipeline.common_models import BOOK_REPORTS_DIR, DroppedHadithRow, STAGE_B_DIR

        graded_p = STAGE_B_DIR / "b2_graded.jsonl"
        quar_p = STAGE_B_DIR / "b2_quarantine.jsonl"
        report_p = BOOK_REPORTS_DIR / "15b_stage_b_grading_report.md"
        self.assertTrue(graded_p.exists(), "Run py -m scripts.pipeline.global_grading first")
        self.assertTrue(quar_p.exists())
        self.assertTrue(report_p.exists())

        nasai_unk = 0
        majma_fold = 0
        majma_rescue = 0
        majma_unmatched = 0
        total_graded = 0
        with graded_p.open(encoding="utf-8") as f:
            for ln in f:
                if not ln.strip():
                    continue
                r = json.loads(ln)
                total_graded += 1
                self.assertNotEqual(r["grade_tier"], "daif_consensus")
                if r["book_id"] in (1681, 1727) and r["narration_type"] in ("marfu", "qudsi"):
                    self.assertEqual(r["grade_tier"], "sahih", f"Sahihayn immunity violated on {r['book_id']}#{r['hadith_num']}")
                if r["grade_tier"] == "mukhtalaf":
                    self.assertTrue((r.get("grade_authenticated_by") or "").strip())
                    self.assertTrue(1 <= len(r.get("grade_weakened_list") or []) <= 3)
                if r["book_id"] == 829 and r["grade_tier"] == "unknown":
                    nasai_unk += 1
                if r["book_id"] == 61 and r.get("is_ahmad_only_in_majma"):
                    ao_st = r.get("b2_majma_ao_status") or ""
                    if ao_st == "fold":
                        self.assertIsNotNone(r.get("b2_fold_into_target"))
                        majma_fold += 1
                    elif ao_st == "rescue_mukhtalaf":
                        majma_rescue += 1
                    else:
                        majma_unmatched += 1

        self.assertGreaterEqual(total_graded, 83000)
        self.assertLessEqual(nasai_unk, 2500)
        self.assertTrue(820 <= majma_fold <= 960)
        self.assertTrue(240 <= majma_rescue <= 330)
        self.assertEqual(majma_fold + majma_rescue + majma_unmatched, 1267)

        # Spot-check quarantine JSONL deserializes cleanly into DroppedHadithRow
        q_count = 0
        q_rescued = 0
        with quar_p.open(encoding="utf-8") as f:
            for ln in f:
                if not ln.strip():
                    continue
                q = DroppedHadithRow.from_dict(json.loads(ln))
                q_count += 1
                if q.rescued_by_matn_hash:
                    q_rescued += 1
        self.assertGreaterEqual(q_count, 15800)
        self.assertGreaterEqual(q_rescued, 1500)

        rep_txt = report_p.read_text(encoding="utf-8")
        self.assertIn("✅ PASS", rep_txt)

    def test_b3_global_dedupe_guardrails_and_clustering(self) -> None:
        from scripts.pipeline.common_arabic import compute_matn_hash, normalize_ar
        from scripts.pipeline.global_dedupe import run_global_dedupe_on_records

        def _b2_row(
            bid: int,
            bname: str,
            tier: int,
            weight: int,
            hnum: str,
            matn: str,
            *,
            sahabi: str = "أَبِي هُرَيْرَةَ",
            grade: str = "sahih",
            auth: str = "مصحّح",
            weaks: list[str] | None = None,
            ntype: str = "marfu",
            int_takh: list[dict] | None = None,
        ) -> dict:
            mc = normalize_ar(matn)
            return {
                "book_id": bid,
                "book_name": bname,
                "tier": tier,
                "authority_weight": weight,
                "hadith_num": hnum,
                "hadith_num_int": int(hnum) if hnum.isdigit() else None,
                "vol": "1",
                "page_num": 20,
                "chapter_ar": "كتاب الصلاة",
                "sahabi_name": sahabi,
                "matn_original": matn,
                "matn_clean": mc,
                "matn_word_count": len(mc.split()),
                "matn_hash": compute_matn_hash(mc),
                "grade_tier": grade,
                "grade_authenticated_by": auth,
                "grade_weakened_list": list(weaks or []),
                "grade_note_ar": "",
                "narration_type": ntype,
                "is_ahmad_only_in_majma": False,
                "internal_takhrij": list(int_takh or []),
                "local_cluster_id": None,
                "drop_reason": "",
                "raw_footnote": "",
                "b2_grading_source": "",
            }

        # 1. Decision #4: identical Matn across marfu / mawquf / maqtu MUST NEVER merge, MUST share cluster_id!
        m_mm = "ما كنا نقيل ولا نتغدى إلا بعد صلاة الجمعة في المدينة"
        # 2. Short-Matn Guard (< 4 content tokens): same Sahabi merges; diff Sahabi stays separate!
        m_short = "توضأ مرتين مرتين"
        # 3. Transitive Drift Guard (A~B~C where A~B >=0.88, B~C >=0.88, A~C < 0.84)
        base_tokens = "صلى النبي الفجر بغلس ثم جلس يذكر ربه حتى طلعت الشمس بيضاء نقية صافية جدا"
        mid_tokens = "صلى النبي الفجر بغلس ثم جلس يذكر ربه حتى طلعت الشمس بيضاء نقية صافية جدا مباركة"
        far_tokens = "صلى النبي الفجر بغلس ثم جلس يذكر ربه حتى طلعت الشمس بيضاء نقية جدا مباركة حسنة جميلة مشرقة"
        # 4. Safe Subset-Superset (short sahih T1 folds into long sahih T1)
        m_long_t1 = "سئل عن الوضوء من لحوم الإبل فقال توضؤوا منها وسئل عن الصلاة في مبارك الإبل فقال لا تصلوا فيها فإنها من الشياطين"
        m_short_t1 = "سئل عن الوضوء من لحوم الإبل فقال توضؤوا منها وسئل عن الصلاة في مبارك الإبل"
        # 5. Sahihayn Primacy Guard & Grade Monotonicity in Subset
        m_bukh_short = "بني الإسلام على خمس شهادة أن لا إله إلا الله وإقام الصلاة وإيتاء الزكاة"
        m_ahmad_long = "بني الإسلام على خمس شهادة أن لا إله إلا الله وإقام الصلاة وإيتاء الزكاة وحج البيت وصوم رمضان وذكر قصة طويلة عريضة عن الأعرابي"
        m_mukh_long = "من سلك طريقا يلتمس فيه علما سهل الله له طريقا إلى الجنة وذكر قصة إضافية طويلة مختلف فيها في سندها"
        m_sahih_short = "من سلك طريقا يلتمس فيه علما سهل الله له طريقا إلى الجنة"
        # 6. Sahabi promotion + Witness Sahabi preservation
        m_witness = "صلوا في مرابض الغنم ولا تصلوا في أعطان الإبل فإنها خلقت من الشياطين"

        records = [
            # Decision #4 triad
            _b2_row(1681, "صحيح البخاري", 1, 100, "939", m_mm, sahabi="سهل بن سعد", ntype="marfu"),
            _b2_row(98138, "سنن ابن ماجه", 1, 86, "1099", m_mm, sahabi="سهل بن سعد", ntype="mawquf"),
            _b2_row(1699, "موطأ مالك", 1, 84, "55", m_mm, sahabi="سعيد بن المسيب", ntype="maqtu"),
            # Short-Matn Guard (< 4 semantic tokens)
            _b2_row(1681, "صحيح البخاري", 1, 100, "158", m_short, sahabi="عبد الله بن زيد"),
            _b2_row(1446, "صحيح ابن خزيمة", 3, 65, "170", m_short, sahabi="عبد الله بن زيد"),
            _b2_row(117359, "سنن أبي داود", 1, 90, "136", m_short, sahabi="أبي هريرة"),
            # Transitive Drift chain A ~ B ~ C
            _b2_row(1727, "صحيح مسلم", 1, 98, "100", base_tokens, sahabi="جابر بن سمرة"),
            _b2_row(117359, "سنن أبي داود", 1, 90, "101", mid_tokens, sahabi="جابر بن سمرة"),
            _b2_row(25794, "مسند أحمد", 1, 80, "102", far_tokens, sahabi="جابر بن سمرة"),
            # Safe Subset-Superset (T1 -> T1 same Sahabi)
            _b2_row(117359, "سنن أبي داود", 1, 90, "184", m_long_t1, sahabi="البراء بن عازب"),
            _b2_row(98138, "سنن ابن ماجه", 1, 86, "494", m_short_t1, sahabi="البراء بن عازب"),
            # Sahihayn Primacy Guard: Bukhari MUST NOT fold into longer Ahmad!
            _b2_row(1681, "صحيح البخاري", 1, 100, "8", m_bukh_short, sahabi="ابن عمر"),
            _b2_row(25794, "مسند أحمد", 1, 80, "500", m_ahmad_long, sahabi="ابن عمر"),
            # Grade Monotonicity Guard: sahih short MUST NOT fold into mukhtalaf long!
            _b2_row(1363, "جامع الترمذي", 1, 90, "2646", m_sahih_short, sahabi="أبي هريرة", grade="sahih"),
            _b2_row(1200, "المستدرك", 3, 60, "300", m_mukh_long, sahabi="أبي هريرة", grade="mukhtalaf", weaks=["الذهبي"]),
            # Sahabi promotion (rep has bare kinship 'أبيه' -> promoted from peer!) + witness Sahabi preserved
            _b2_row(1363, "جامع الترمذي", 1, 90, "348", m_witness, sahabi="أبيه"),
            _b2_row(25794, "مسند أحمد", 1, 80, "17351", m_witness, sahabi="أبي هريرة"),
            _b2_row(1446, "صحيح ابن خزيمة", 3, 65, "700", m_witness, sahabi="البراء بن عازب"),
        ]

        res = run_global_dedupe_on_records(records)
        by_bh = {(r.book_id, r.hadith_num): r for r in res.rows}

        # Zero Citation Loss & Zero Violations
        self.assertEqual(res.stats["missing_citation_keys"], 0)
        self.assertEqual(res.stats["marfu_mawquf_merge_violations"], 0)
        self.assertEqual(res.stats["sahihayn_violations"], 0)

        # Decision #4: all 3 kept separate AND share same cluster_id!
        self.assertIn((1681, "939"), by_bh)
        self.assertIn((98138, "1099"), by_bh)
        self.assertIn((1699, "55"), by_bh)
        cid_mm = by_bh[(1681, "939")].cluster_id
        self.assertIsNotNone(cid_mm)
        self.assertEqual(by_bh[(98138, "1099")].cluster_id, cid_mm)
        self.assertEqual(by_bh[(1699, "55")].cluster_id, cid_mm)

        # Short-Matn Guard: 1446#170 folded into 1681#158 (same Sahabi), while 117359#136 stayed separate (diff Sahabi)!
        self.assertIn((1681, "158"), by_bh)
        self.assertNotIn((1446, "170"), by_bh)
        self.assertIn((117359, "136"), by_bh)

        # Transitive Drift Guard: 25794#102 ejected from 1727#100 and linked via cluster_id!
        self.assertIn((1727, "100"), by_bh)
        self.assertIn((25794, "102"), by_bh)
        self.assertIsNotNone(by_bh[(1727, "100")].cluster_id)
        self.assertEqual(by_bh[(1727, "100")].cluster_id, by_bh[(25794, "102")].cluster_id)

        # Safe Subset-Superset: 98138#494 folded into 117359#184 with relation='مختصر'
        self.assertIn((117359, "184"), by_bh)
        self.assertNotIn((98138, "494"), by_bh)
        self.assertTrue(
            any(c["book_id"] == 98138 and c["hadith_num"] == "494" and c["relation"] == "مختصر"
                for c in by_bh[(117359, "184")].takhrij_other_sources)
        )

        # Sahihayn Primacy Guard & Grade Monotonicity: both stayed TOP_LEVEL & linked via cluster_id!
        self.assertIn((1681, "8"), by_bh)
        self.assertIn((25794, "500"), by_bh)
        self.assertEqual(by_bh[(1681, "8")].cluster_id, by_bh[(25794, "500")].cluster_id)
        self.assertIn((1363, "2646"), by_bh)
        self.assertIn((1200, "300"), by_bh)
        self.assertEqual(by_bh[(1363, "2646")].cluster_id, by_bh[(1200, "300")].cluster_id)

        # Sahabi promotion & Witness Sahabi preservation
        rep_w = by_bh[(1363, "348")]
        self.assertIn("هريرة", rep_w.sahabi_name)
        self.assertTrue(
            any(c["book_id"] == 1446 and "البراء" in (c.get("sahabi_name") or "")
                for c in rep_w.takhrij_other_sources)
        )

    def test_b3_final_rows_certified(self) -> None:
        from collections import Counter
        import json
        from scripts.pipeline.common_models import BOOK_REPORTS_DIR, FinalHadithRow, STAGE_B_DIR

        final_p = STAGE_B_DIR / "b3_final_rows.jsonl"
        report_p = BOOK_REPORTS_DIR / "15c_stage_b_dedupe_report.md"
        self.assertTrue(final_p.exists(), "Run py -m scripts.pipeline.global_dedupe first")
        self.assertTrue(report_p.exists())

        rows: list[FinalHadithRow] = []
        cl_sizes: Counter[str] = Counter()
        with final_p.open(encoding="utf-8") as f:
            for ln in f:
                if not ln.strip():
                    continue
                r = FinalHadithRow.from_dict(json.loads(ln))
                rows.append(r)
                self.assertNotEqual(r.grade_tier, "daif_consensus")
                self.assertTrue(r.matn_clean.strip())
                if r.book_id in (1681, 1727) and r.narration_type in ("marfu", "qudsi"):
                    self.assertEqual(r.grade_tier, "sahih")
                if r.grade_tier == "mukhtalaf":
                    self.assertTrue(r.grade_authenticated_by.strip())
                    self.assertTrue(r.grade_weakened_by.strip())
                    self.assertLessEqual(len(r.grade_weakened_by.split("؛")), 3)
                if r.cluster_id:
                    cl_sizes[r.cluster_id] += 1

        self.assertTrue(60000 <= len(rows) <= 72000)
        self.assertLessEqual(max(cl_sizes.values()), 25)

        by_bh = {(r.book_id, str(r.hadith_num or "")): r for r in rows}
        # Golden Case 1: Muslim #597 (تمام المائة) preserved top-level with Ahmad #8834 & Ibn Khuzaymah #750 folded
        self.assertIn((1727, "597"), by_bh)
        m597_folded = {(c["book_id"], str(c["hadith_num"])) for c in by_bh[(1727, "597")].takhrij_other_sources}
        self.assertIn((25794, "8834"), m597_folded)
        self.assertIn((1446, "750"), m597_folded)

        # Golden Case 2: Muslim #360 & Abu Dawud #184 preserved top-level with folded counterparts
        self.assertIn((1727, "360"), by_bh)
        self.assertIn((1446, "31"), {(c["book_id"], str(c["hadith_num"])) for c in by_bh[(1727, "360")].takhrij_other_sources})
        self.assertIn((117359, "184"), by_bh)
        self.assertIn((98138, "494"), {(c["book_id"], str(c["hadith_num"])) for c in by_bh[(117359, "184")].takhrij_other_sources})

        # Golden Case 3: Tier-3 exact matches folded into Bukhari / Muslim
        self.assertNotIn((1200, "1120"), by_bh)
        self.assertNotIn((1446, "2259"), by_bh)

        # Golden Case 4: Bukhari #939 (marfu) & Ibn Majah #1099 (mawquf) separate & same cluster_id!
        self.assertIn((1681, "939"), by_bh)
        self.assertIn((98138, "1099"), by_bh)
        self.assertIsNotNone(by_bh[(1681, "939")].cluster_id)
        self.assertEqual(by_bh[(1681, "939")].cluster_id, by_bh[(98138, "1099")].cluster_id)

        rep_txt = report_p.read_text(encoding="utf-8")
        self.assertIn("✅ PASS", rep_txt)


if __name__ == "__main__":
    unittest.main()
