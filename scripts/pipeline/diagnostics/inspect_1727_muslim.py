"""Deep in-RAM structural diagnostic for Sahih Muslim (turath_id=1727, rank 02).

Inspects all 7,495 pages locally in RAM without printing raw book dumps.
Verifies:
  1. Muqaddimah (p1..p59) page-by-page inventory & exact boundary with Kitab al-Iman (p60).
  2. 100% audit of all 3,023 <hr> tags and 8 '_________' separators (confirming Abd al-Baqi footnotes).
  3. Complete numbering taxonomy (1..3033 roots + all sub-chains, OCR typos, missing/outlier roots, zero-header pages).
  4. Inline vs multi-page continuations, Tahwil (ح), Imam Muslim / Ibrahim b. Sufyan remarks, ref-only stubs vs Ziyadat.
  5. Golden test hadiths (#1..#8, #360, #597, #3033) and Qudsi/Mu'allaq/Mawquf/Maqtu' distribution.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import html
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.pipeline.common_arabic import ARABIC_CHAR_MAP, clean_raw_markup, normalize_ar, strip_diacritics

RAW_PATH = ROOT / "data" / "raw" / "1727.json"
META_PATH = ROOT / "data" / "raw" / "1727.meta.json"

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
UNDERSCORE_SEP_RE = re.compile(r"\n?\s*_{5,}\s*\n?")
HR_RE = re.compile(r"<hr\s*/?>", re.IGNORECASE)
TITLE_SPAN_RE = re.compile(r'<span\s+data-type="title"([^>]*)>(.*?)</span>', re.DOTALL | re.IGNORECASE)


def to_ascii(s: str) -> str:
    return s.translate(AR_DIGITS)


def preview(s: str, n: int = 120) -> str:
    return re.sub(r"\s+", " ", s).strip()[:n]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.perf_counter()

    data = json.loads(RAW_PATH.read_text(encoding="utf-8"))
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    pages = data["pages"]
    indexes = meta["indexes"]
    headings = indexes["headings"]

    # Build heading lookup by page
    hd_by_page: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for h in headings:
        hd_by_page[int(h["page"])].append((int(h["level"]), str(h["title"])))

    # =========================================================================
    # 1. MUQADDIMAH (p1..p61) FULL AUDIT
    # =========================================================================
    print("=== 1. MUQADDIMAH (p1..p61) AUDIT ===")
    for idx1 in range(1, 62):
        pg = pages[idx1 - 1]
        raw = html.unescape(pg["text"] or "")
        body = HR_RE.split(UNDERSCORE_SEP_RE.split(raw, maxsplit=1)[0], maxsplit=1)[0]
        body_clean = clean_raw_markup(body, preserve_newlines=False)
        has_hr = bool(HR_RE.search(raw))
        has_us = bool(UNDERSCORE_SEP_RE.search(raw))
        hds = [f"L{l}:{preview(t,45)}" for l, t in hd_by_page.get(idx1, [])]
        # Print key pages: all headings, all numbered, plus first/last of each chapter
        is_num = bool(re.match(r"^(?:<span[^>]*>.*?</span>\s*)*[٠-٩0-9\(\[]", body.strip(), re.S))
        if hds or is_num or idx1 in (1, 2, 3, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 25, 26, 52, 59, 60, 61):
            print(
                f"  p{idx1:>2} (pg={pg['page']:>2}, hr={int(has_hr)}, us={int(has_us)}) "
                f"{'[' + '; '.join(hds) + '] ' if hds else ''}"
                f"| {preview(body_clean, 105)}"
            )

    # =========================================================================
    # 2. 100% AUDIT OF ALL <hr> (3,023) & '_________' (8) SEPARATORS
    # =========================================================================
    print("\n=== 2. 100% AUDIT OF <hr> AND '_________' SEPARATORS ===")
    hr_after_has_hadith_num = []
    hr_after_has_haddathana = []
    hr_after_has_span = []
    hr_before_has_nawawi = []
    hr_after_has_nawawi = 0
    hr_after_starts: Counter[str] = Counter()
    body_has_caret_post_muq = []

    for i, pg in enumerate(pages):
        idx1 = i + 1
        raw = html.unescape(pg["text"] or "")
        # Split underscore first (only p3..p10)
        b_us = UNDERSCORE_SEP_RE.split(raw, maxsplit=1)[0]
        parts = HR_RE.split(b_us, maxsplit=1)
        body = parts[0]
        after = parts[1].strip() if len(parts) > 1 else ""

        if idx1 >= 60:
            if "قال النووي" in normalize_ar(body):
                hr_before_has_nawawi.append((idx1, preview(body, 110)))
            if re.search(r"\(\^[٠-٩0-9]{1,2}\)", body):
                body_has_caret_post_muq.append((idx1, preview(body, 110)))

        if after:
            if "قال النووي" in normalize_ar(after):
                hr_after_has_nawawi += 1
            if "<span" in after.lower():
                hr_after_has_span.append((idx1, preview(after, 120)))
            if re.search(r"(?m)^\s*[٠-٩0-9]{1,4}\s*[-–—]\s*\([٠-٩0-9]{1,4}\)", after):
                hr_after_has_hadith_num.append((idx1, preview(after, 120)))
            if re.match(r"^(?:و?حَدَّثَن|و?حدثن|أخبرن|أَخْبَرَن)", after):
                hr_after_has_haddathana.append((idx1, preview(after, 120)))
            # Categorize start of after-<hr>
            if after.startswith("("):
                hr_after_starts["starts_with_(gloss)"] += 1
            elif after.startswith("["):
                hr_after_starts["starts_with_[note]"] += 1
            elif after.startswith("قال ") or after.startswith("قَالَ "):
                hr_after_starts["starts_with_qala"] += 1
            elif after.startswith("قوله") or after.startswith("قَوْلُهُ"):
                hr_after_starts["starts_with_qawluhu"] += 1
            else:
                hr_after_starts[f"other:{preview(after, 20)}"] += 1

    print(f"After <hr> contains numbered hadith: {len(hr_after_has_hadith_num)} -> {hr_after_has_hadith_num[:5]}")
    print(f"After <hr> starts with haddathana/akhbarana: {len(hr_after_has_haddathana)} -> {hr_after_has_haddathana[:5]}")
    print(f"After <hr> contains <span>: {len(hr_after_has_span)} -> {hr_after_has_span[:5]}")
    print(f"'قال النووي' BEFORE <hr> (p60+): {len(hr_before_has_nawawi)} | AFTER <hr>: {hr_after_has_nawawi}")
    if hr_before_has_nawawi:
        print("  samples before <hr>:", hr_before_has_nawawi[:5])
    print(f"Caret (^N) in body p60+: {len(body_has_caret_post_muq)}")
    print("Top after-<hr> opener patterns:", dict(hr_after_starts.most_common(10)))

    # =========================================================================
    # 3. COMPLETE NUMBERING & PAGE-STRUCTURE AUDIT (p60..p7495 + p11..p19)
    # =========================================================================
    print("\n=== 3. COMPLETE NUMBERING & PAGE-STRUCTURE AUDIT (p60..p7495) ===")
    # Comprehensive header regex covering:
    # - ch - (root) / ch م - (root) / ch - م - (root) / ch/ch2 - (root) / ch (root)
    # - (root) - / (root/root2) / ch - (root/root2)
    # - OCR typos: ch - ٠root) / ch - ٠ (root) / ch - (root٩ / (root٩ / ch - root)
    # - Simple N - <isnad> (e.g. without root)
    HDR_RE = re.compile(
        r"^(?:"
        r"(?P<ch>[٠-٩0-9]{1,4}(?:\s*/\s*[٠-٩0-9]{1,4})?)"
        r"(?:\s*[-–—]?\s*(?P<m1>م)\s*)?"
        r"\s*[-–—]?\s*"
        r"(?:٠\s*)?"
        r"(?:\(\s*(?P<rt1>[٠-٩0-9]{1,5}(?:\s*/\s*[٠-٩0-9]{1,5})?)\s*[\)٩]|(?P<rt_ocr_open>٠[٠-٩0-9]{1,4})\))"
        r"|"
        r"\(\s*(?P<rt2>[٠-٩0-9]{1,5}(?:\s*/\s*[٠-٩0-9]{1,5})?)\s*[\)٩]\s*[-–—]?\s*(?P<m2>\(م\)|م\s*[-–—])?"
        r")\s*[-–—]?\s*(?P<rest>.*)$"
    )
    SIMPLE_DASH_RE = re.compile(r"^([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$")

    pages_by_hdr_count: Counter[int] = Counter()
    zero_hdr_pages: list[tuple[int, str, str]] = []
    multi_hdr_pages: list[tuple[int, int, str]] = []
    simple_dash_cases: list[tuple[int, int, str]] = []
    ocr_or_special_hdrs: list[tuple[int, str]] = []
    root_occurrences: dict[int, list[int]] = defaultdict(list)
    outlier_roots: list[tuple[int, int, str]] = []
    inline_hdr_hits: list[tuple[int, str]] = []
    span_swallowed_num: list[tuple[int, str]] = []
    missing_level_spans_unmatched = 0

    # Check title spans missing data-level against meta.indexes.headings
    meta_hd_map: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for h in headings:
        meta_hd_map[int(h["page"])].append((int(h["level"]), normalize_ar(str(h["title"]))))

    all_blocks_post_iman = 0
    for idx1 in range(60, len(pages) + 1):
        pg = pages[idx1 - 1]
        raw = html.unescape(pg["text"] or "")
        body = HR_RE.split(UNDERSCORE_SEP_RE.split(raw, maxsplit=1)[0], maxsplit=1)[0]

        # Check title spans
        for sm in TITLE_SPAN_RE.finditer(body):
            attrs, inner = sm.group(1), sm.group(2)
            if "data-level=" not in attrs:
                inner_n = normalize_ar(inner)
                matched = any(inner_n == mn or inner_n in mn or mn in inner_n for _, mn in meta_hd_map.get(idx1, []))
                if not matched:
                    missing_level_spans_unmatched += 1
            if re.search(r"[٠-٩0-9]{1,4}\s*[-–—]\s*\([٠-٩0-9]", inner):
                span_swallowed_num.append((idx1, preview(inner, 100)))

        body_nospan = TITLE_SPAN_RE.sub("\n", body).strip()
        lines = [ln.strip() for ln in body_nospan.splitlines() if ln.strip()]
        # Strip leading stray period left after </span>. as seen on p5578!
        cleaned_lines = []
        for ln in lines:
            ln2 = re.sub(r"^\.\s*", "", ln)
            if ln2:
                cleaned_lines.append(ln2)

        hdrs_on_page = 0
        for ln in cleaned_lines:
            # Check inline dual header mid-line
            if re.search(r"[\.\»\"!؟]\s+(?:[٠-٩0-9]{1,4}\s*(?:م\s*)?[-–—]\s*)?\([٠-٩0-9]{1,4}\)", ln):
                inline_hdr_hits.append((idx1, preview(ln, 130)))

            m = HDR_RE.match(ln)
            if m:
                hdrs_on_page += 1
                all_blocks_post_iman += 1
                rt_str = m.group("rt1") or m.group("rt2") or m.group("rt_ocr_open") or ""
                is_ocr = bool(m.group("rt_ocr_open")) or ("٩" in ln[:25] and ")" not in ln[:25]) or ("٠ (" in ln[:20])
                if is_ocr or m.group("m1") or m.group("m2") or ("/" in rt_str) or (m.group("ch") and "/" in m.group("ch")):
                    if len(ocr_or_special_hdrs) < 60:
                        ocr_or_special_hdrs.append((idx1, preview(ln, 100)))
                rt_clean = to_ascii(rt_str)
                if rt_clean.startswith("0") and len(rt_clean) >= 2:
                    rt_clean = rt_clean[1:]
                for part in rt_clean.split("/"):
                    part = part.strip()
                    if part.isdigit():
                        rn = int(part)
                        # Check OCR closing-paren-as-9 (e.g. 5889 -> 588, 7889 -> 788)
                        if rn > 3033:
                            outlier_roots.append((idx1, rn, preview(ln, 100)))
                        else:
                            root_occurrences[rn].append(idx1)
                continue

            ms = SIMPLE_DASH_RE.match(ln)
            if ms:
                n = int(to_ascii(ms.group(1)))
                rest = ms.group(2)
                if not re.match(r"^(?:باب|بَاب|كتاب|كِتَاب|أبواب)", rest):
                    simple_dash_cases.append((idx1, n, preview(ln, 115)))
                    hdrs_on_page += 1
                    all_blocks_post_iman += 1

        pages_by_hdr_count[hdrs_on_page] += 1
        if hdrs_on_page == 0:
            cat = "empty_after_span" if not cleaned_lines else (
                "starts_isnad" if re.match(r"^(?:و?حَدَّثَن|و?حدثن|و?أَخْبَرَن|و?أخبرن|قَالَ|قال|عَنْ|عن)", cleaned_lines[0])
                else "continuation_or_other"
            )
            zero_hdr_pages.append((idx1, cat, preview(" ".join(cleaned_lines), 105)))
        elif hdrs_on_page >= 2:
            multi_hdr_pages.append((idx1, hdrs_on_page, preview(" | ".join(cleaned_lines), 120)))

    print(f"Total post-Iman pages: {len(pages) - 59} | parsed headers: {all_blocks_post_iman}")
    print("Headers per page distribution:", dict(sorted(pages_by_hdr_count.items())))
    print(f"Title spans missing data-level unmatched in meta.indexes.headings: {missing_level_spans_unmatched}")
    print(f"Spans swallowing hadith numbers: {len(span_swallowed_num)} -> {span_swallowed_num[:5]}")
    print(f"Inline dual headers mid-line: {len(inline_hdr_hits)}")
    for x in inline_hdr_hits[:10]:
        print("  inline:", x)

    zero_cats = Counter(c for _, c, _ in zero_hdr_pages)
    print(f"\nZero-header pages ({len(zero_hdr_pages)}): {dict(zero_cats)}")
    for cat in ("starts_isnad", "continuation_or_other", "empty_after_span"):
        samps = [(p, s) for p, c, s in zero_hdr_pages if c == cat]
        print(f"  [{cat}] count={len(samps)} samples:")
        for p, s in samps[:8]:
            print(f"    p{p}: {s}")

    print(f"\nMulti-header pages (>=2): {len(multi_hdr_pages)}")
    for x in multi_hdr_pages[:10]:
        print("  multi:", x)

    print(f"\nSIMPLE_DASH (no root paren) cases ({len(simple_dash_cases)}):")
    # Inspect pattern distribution of simple_dash_cases!
    simple_sub = Counter()
    for p1, n, s in simple_dash_cases:
        if re.search(r"\([٠-٩0-9]", s[:30]):
            simple_sub["has_paren_nearby"] += 1
        elif re.match(r"^[٠-٩0-9]+\s*[-–—]\s*(?:و?حدثن|و?حَدَّثَن|و?اخبرن|و?أَخْبَرَن|و?أخبرن|و?قال|و?قَالَ|عن|عَنْ)", s):
            simple_sub["plain_num_isnad_NO_ROOT_PAREN"] += 1
        else:
            simple_sub["other_simple"] += 1
    print("  simple_dash breakdown:", dict(simple_sub))
    for p1, n, s in simple_dash_cases[:25]:
        print(f"  p{p1} (#{n}): {s}")

    print(f"\nOutlier root numbers (>3033): {len(outlier_roots)}")
    for x in outlier_roots[:25]:
        print("  outlier:", x)

    # Check missing roots in 8..3033
    missing_8_3033 = [r for r in range(8, 3034) if r not in root_occurrences]
    print(f"\nMissing roots in 8..3033: {len(missing_8_3033)} -> {missing_8_3033}")
    # Inspect meta.indexes.numbers page for each missing root!
    meta_nums = indexes.get("numbers", {})
    for mr in missing_8_3033[:30]:
        mp = meta_nums.get(str(mr))
        if mp:
            raw_mp = html.unescape(pages[mp - 1]["text"] or "")
            b_mp = TITLE_SPAN_RE.sub("", HR_RE.split(raw_mp, maxsplit=1)[0]).strip()
            print(f"  MISSING root ({mr}) -> meta page p{mp}: {preview(b_mp, 120)}")
        else:
            print(f"  MISSING root ({mr}) -> NOT in meta.indexes.numbers!")

    # =========================================================================
    # 4. CHECK ROOT #1..#7 (Muqaddimah) + #8 + #360 + #597 + #3033 FULL CHAIN STRUCTURE
    # =========================================================================
    print("\n=== 4. SAMPLE ROOT CHAINS (p11..19, p62..68, p745..746, p1293..1294) ===")
    for label, rng in [
        ("Muq #1..#7", [11, 12, 13, 14, 15, 18, 19]),
        ("Iman #8", [62, 63, 64, 65]),
        ("Camel #360", [745, 746]),
        ("Tasbih #597", [1293, 1294]),
    ]:
        print(f"  --- {label} ---")
        for p1 in rng:
            raw = html.unescape(pages[p1 - 1]["text"] or "")
            body = TITLE_SPAN_RE.sub("", HR_RE.split(raw, maxsplit=1)[0]).strip()
            print(f"    p{p1} (v{pages[p1-1]['vol']}/pg{pages[p1-1]['page']}): {preview(body, 220)}")

    # =========================================================================
    # 5. CHECK REMARKS, REF-ONLY STUBS, NEWLINE-BEFORE-SAHABI, QUDSI/MAWQUF/MAQTU
    # =========================================================================
    print("\n=== 5. ISNAD, REMARKS & NARRATION TYPES (p60..p7495) ===")
    newline_pages = 0
    post_iman_pages = 0
    muslim_remark_samples = []
    ibrahim_remark_samples = []
    yahya_remark_samples = []
    ref_only_cand = 0
    ref_with_ziyadah_cand = 0
    muallaq_cand = []

    for idx1 in range(60, len(pages) + 1):
        raw = html.unescape(pages[idx1 - 1]["text"] or "")
        body = TITLE_SPAN_RE.sub("", HR_RE.split(raw, maxsplit=1)[0]).strip()
        if not body:
            continue
        post_iman_pages += 1
        lines = [l.strip() for l in body.splitlines() if l.strip()]
        if len(lines) >= 2:
            newline_pages += 1
        norm_b = normalize_ar(body)
        if re.search(r"\b(?:قال مسلم|قال ابو الحسين)\b", norm_b) and len(muslim_remark_samples) < 8:
            muslim_remark_samples.append((idx1, preview(body, 150)))
        if re.search(r"\b(?:قال ابو اسحاق|قال ابراهيم)\b", norm_b) and len(ibrahim_remark_samples) < 8:
            ibrahim_remark_samples.append((idx1, preview(body, 150)))
        if re.search(r"\bقال يحيي\b", norm_b) and len(yahya_remark_samples) < 5:
            yahya_remark_samples.append((idx1, preview(body, 150)))

        words = norm_b.split()
        if len(words) <= 45 and re.search(r"(?:بمثله|مثله|نحوه|بنحوه|بهذا الاسناد|بمعناه)\s*$", norm_b):
            if re.search(r"(?:غير انه|الا انه|وزاد|زاد فيه|وقال فيه|وفي حديثه|الا ان)", norm_b):
                ref_with_ziyadah_cand += 1
            else:
                ref_only_cand += 1
        # Check potential mu'allaq (no haddathana/akhbarana/anbaana at start)
        m_hdr = HDR_RE.match(re.sub(r"^\.\s*", "", lines[0])) if lines else None
        if m_hdr:
            rest_n = normalize_ar(m_hdr.group("rest") or "")
            if rest_n and not re.match(r"^(?:و?حدثن|و?اخبرن|و?انبان|و?حدثت|و?سمعت|و?عن |و?قال حدثن|و?قال اخبرن)", rest_n):
                if len(muallaq_cand) < 15:
                    muallaq_cand.append((idx1, preview(lines[0], 125)))

    print(f"Multi-line body pages: {newline_pages} / {post_iman_pages} ({newline_pages/max(1,post_iman_pages):.1%})")
    print(f"Ref-only stub candidates (<=45w, no ziyadah): {ref_only_cand} | With ziyadah: {ref_with_ziyadah_cand}")
    print(f"Non-haddathana header openings (mu'allaq / narrator-first / etc.): {len(muallaq_cand)}+")
    for x in muallaq_cand[:12]:
        print("  open:", x)
    print("Samples 'قال مسلم / قال أبو الحسين':")
    for x in muslim_remark_samples[:6]:
        print(" ", x)
    print("Samples 'قال أبو إسحاق / قال إبراهيم':")
    for x in ibrahim_remark_samples[:6]:
        print(" ", x)
    print("Samples 'قال يحيى':")
    for x in yahya_remark_samples[:4]:
        print(" ", x)

    print(f"\nDone in {time.perf_counter() - t0:.2f}s")


if __name__ == "__main__":
    main()
