"""Forensic in-memory structural inspection for Sunan al-Darimi (21795 — Husayn Salim Asad).

Zero-token inspection script: reads data/raw/21795.json and data/raw/21795.meta.json
completely in RAM and prints compact quantitative summaries and targeted anomalies.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import html
import json
from pathlib import Path
import re
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    LIGATURE_MAP,
    clean_raw_markup,
    normalize_ar,
    strip_diacritics,
)

RAW_PATH = ROOT / "data" / "raw" / "21795.json"
META_PATH = ROOT / "data" / "raw" / "21795.meta.json"


def p_int(s: str) -> int:
    return int(s.translate(ARABIC_CHAR_MAP))


def main() -> None:
    t0 = time.perf_counter()
    raw = json.loads(RAW_PATH.read_text(encoding="utf-8"))
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    pages = raw["pages"] if isinstance(raw, dict) and "pages" in raw else raw
    indexes = meta.get("indexes", {})
    m = meta.get("meta", {})

    print("=" * 72)
    print("1. FILE & META GEOMETRY")
    print("=" * 72)
    print("raw top keys:", list(raw.keys()) if isinstance(raw, dict) else type(raw).__name__)
    print("pages count:", len(pages), "| empty text pages:", sum(1 for p in pages if not (p.get("text") or "").strip()))
    print("meta:", {k: m.get(k) for k in ("id", "name", "printed", "author_page_start", "type", "cat_id")})
    print(
        "indexes keys:",
        {k: (len(v) if isinstance(v, (list, dict)) else v) for k, v in indexes.items()},
    )
    non_auth = indexes.get("non_author", [])
    print("non_author len:", len(non_auth), "sample:", non_auth[:15], "...", non_auth[-10:] if len(non_auth) > 15 else "")

    headings = indexes.get("headings", [])
    lvl_counts = Counter(h.get("level") for h in headings)
    print("headings count:", len(headings), "| levels:", dict(sorted(lvl_counts.items())))
    print("first 15 headings:", [(h.get("page"), h.get("level"), h.get("title", "")[:55]) for h in headings[:15]])
    print("last 10 headings:", [(h.get("page"), h.get("level"), h.get("title", "")[:55]) for h in headings[-10:]])

    # Volume table
    vols: dict[str, list[tuple[int, object]]] = defaultdict(list)
    for idx0, pg in enumerate(pages):
        vols[str(pg.get("vol"))].append((idx0 + 1, pg.get("page")))
    print("\nVolume breakdown:")
    for v, lst in vols.items():
        print(f"  vol={v!r:10s} | count={len(lst):5d} | idx1={lst[0][0]}..{lst[-1][0]} | pg={lst[0][1]}..{lst[-1][1]}")

    # Inspect first 20 pages of book + first 6 pages of each vol + last 5 pages of each vol
    print("\nFirst 12 pages preview:")
    for idx0 in range(min(12, len(pages))):
        pg = pages[idx0]
        txt = (pg.get("text") or "").replace("\n", " // ")
        print(f"  p{idx0+1} (vol={pg.get('vol')}, pg={pg.get('page')}): {txt[:140]}")

    print("\nStart/End of each volume (first 3 & last 2 pages):")
    for v, lst in vols.items():
        for idx1, pno in lst[:3] + lst[-2:]:
            txt = (pages[idx1 - 1].get("text") or "").replace("\n", " // ")
            print(f"  vol={v} p{idx1} (pg={pno}): {txt[:130]}")

    print("\n" + "=" * 72)
    print("2. HTML TAGS, ENTITIES, LIGATURES & FOOTNOTE SEPARATORS")
    print("=" * 72)
    tag_re = re.compile(r"<(/?[a-zA-Z0-9_-]+)([^>]*)>")
    tag_counts: Counter[str] = Counter()
    span_attrs: Counter[str] = Counter()
    entity_counts: Counter[str] = Counter()
    lig_counts: Counter[str] = Counter()
    fn_sep_pages = 0
    hr_pages = 0
    page_marker_count = 0
    dots_pages = 0
    quran_open = 0
    quran_close = 0
    caret_fn_count = 0
    paren_fn_count = 0

    for pg in pages:
        t = pg.get("text") or ""
        for tm in tag_re.finditer(t):
            tag = tm.group(1).lower()
            attrs = tm.group(2).strip()
            tag_counts[tag] += 1
            if tag == "span":
                span_attrs[attrs] += 1
        for em in re.finditer(r"&[a-zA-Z0-9#]+;", t):
            entity_counts[em.group(0)] += 1
        for ch in LIGATURE_MAP:
            c = t.count(ch)
            if c:
                lig_counts[f"U+{ord(ch):04X} ({ch})"] += c
        if re.search(r"_{5,}", t):
            fn_sep_pages += 1
        if "<hr" in t.lower():
            hr_pages += 1
        page_marker_count += len(re.findall(r"⦗[^⦘]*⦘", t))
        if re.search(r"^\s*(?:\.\s*){4,}\s*$", t, re.M):
            dots_pages += 1
        quran_open += t.count("﴿")
        quran_close += t.count("﴾")
        caret_fn_count += len(re.findall(r"\(\^[٠-٩0-9]+\)", t))
        paren_fn_count += len(re.findall(r"\([٠-٩0-9]{1,2}\)", t))

    print("Top HTML tags:", tag_counts.most_common(20))
    print("Top <span> attrs:", span_attrs.most_common(15))
    print("HTML entities:", entity_counts.most_common(15))
    print("Islamic ligatures:", lig_counts.most_common(20))
    print(
        f"fn_sep_pages={fn_sep_pages} | hr_pages={hr_pages} | page_markers={page_marker_count} | "
        f"dots_pages={dots_pages} | quran=({quran_open},{quran_close}) | (^N)={caret_fn_count} | (N)={paren_fn_count}"
    )

    print("\n" + "=" * 72)
    print("3. EDITOR COMMENT TAGS ([تعليق المحقق] & VARIATIONS)")
    print("=" * 72)
    taaliq_variants: Counter[str] = Counter()
    taaliq_pages = 0
    taaliq_total = 0
    bracket_tags: Counter[str] = Counter()
    for pg in pages:
        t = html.unescape(pg.get("text") or "")
        ms = re.findall(r"(?:<span[^>]*>)?\s*\[[^\]]{2,40}\]\s*(?:</span>)?", t)
        page_has_taaliq = False
        for m_str in ms:
            if "تعليق" in m_str or "المحقق" in m_str or "حسين" in m_str:
                taaliq_variants[m_str.strip()] += 1
                taaliq_total += 1
                page_has_taaliq = True
            else:
                norm_b = re.sub(r"\s+", " ", clean_raw_markup(m_str, preserve_newlines=False))
                if len(norm_b) <= 35:
                    bracket_tags[norm_b] += 1
        if page_has_taaliq:
            taaliq_pages += 1
    print(f"taaliq_total={taaliq_total} across {taaliq_pages} pages")
    print("taaliq_variants:", taaliq_variants.most_common(20))
    print("other common [bracket] snippets:", bracket_tags.most_common(25))

    # Also check unbracketed 'تعليق المحقق' or 'قال المحقق'
    unbr_taaliq = sum(len(re.findall(r"(?<!\[)تعليق\s+المحقق", pg.get("text") or "")) for pg in pages)
    qala_muhaqqiq = sum(len(re.findall(r"قال\s+المحقق", pg.get("text") or "")) for pg in pages)
    print(f"unbracketed 'تعليق المحقق'={unbr_taaliq} | 'قال المحقق'={qala_muhaqqiq}")

    print("\n" + "=" * 72)
    print("4. HADITH NUMBERING AUDIT")
    print("=" * 72)
    # Inspect all line-start and inline candidate hadith numbers
    line_num_re = re.compile(r"^\s*(?:<[^>]+>\s*)*([٠-٩0-9]{1,5})\s*([-–—\.\)])\s*(.*)$")
    sep_counts: Counter[str] = Counter()
    nums_seen: list[tuple[int, int, str, str]] = []  # (idx1, num_int, sep, snippet)
    non_dash_samples: list[tuple[int, str, str]] = []

    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        t = html.unescape(pg.get("text") or "")
        for ln in t.splitlines():
            s = ln.strip()
            if not s:
                continue
            # skip title spans except check if number swallowed inside title
            if s.startswith('<span data-type="title"') and s.endswith("</span>"):
                continue
            m_ln = line_num_re.match(s)
            if m_ln:
                n_raw, sep, rest = m_ln.group(1), m_ln.group(2), m_ln.group(3)
                # exclude chapter headings like '١ - بَابُ ...' or '١ - كِتَابُ ...'
                rest_norm = normalize_ar(rest[:40])
                if re.match(r"^(?:باب|كتاب|ابواب)\b", rest_norm):
                    continue
                n_val = p_int(n_raw)
                sep_counts[sep] += 1
                if sep in ("-", "–", "—"):
                    nums_seen.append((idx1, n_val, sep, rest[:80]))
                else:
                    if len(non_dash_samples) < 25:
                        non_dash_samples.append((idx1, f"{n_raw}{sep}", rest[:80]))

    print("Line-start number separators (excl باب/كتاب):", sep_counts.most_common())
    print(f"Dash-numbered lines total: {len(nums_seen)}")
    if nums_seen:
        vals = [x[1] for x in nums_seen]
        uniq = set(vals)
        max_n = indexes.get("number_max") or max(vals)
        print(f"min={min(vals)}, max={max(vals)}, unique={len(uniq)}, meta.number_max={indexes.get('number_max')}")
        expected_set = set(range(1, int(max_n) + 1))
        missing = sorted(expected_set - uniq)
        extra = sorted(uniq - expected_set)
        dups = [k for k, v in Counter(vals).items() if v > 1]
        print(f"Missing from 1..{max_n} ({len(missing)}):", missing[:60])
        print(f"Extra > {max_n} ({len(extra)}):", extra[:30])
        print(f"Duplicate numbers ({len(dups)}):", sorted(dups)[:40])

        # Check out-of-order jumps
        jumps = []
        for k in range(1, len(nums_seen)):
            prev_n = nums_seen[k - 1][1]
            cur_idx1, cur_n, _, snip = nums_seen[k]
            if cur_n != prev_n + 1:
                jumps.append((cur_idx1, prev_n, cur_n, snip[:55]))
        print(f"Sequential jumps (cur != prev+1): {len(jumps)} | first 35:")
        for j in jumps[:35]:
            print("  ", j)

    if non_dash_samples:
        print("Sample non-dash numbered lines:")
        for s in non_dash_samples[:15]:
            print("  ", s)

    # Check inline numbers (number after text on same line, e.g. '[تعليق] ... ٣٤٥ - أخبرنا')
    inline_num_hits = []
    for idx0, pg in enumerate(pages):
        t = html.unescape(pg.get("text") or "")
        for ln in t.splitlines():
            # skip first match at start of line
            for im in re.finditer(r"(?<=\S)\s+([٠-٩0-9]{1,5})\s*[-–—]\s*(?:أَ?خْبَرَنَ|حَدَّ?ثَنَ|أَنْبَأَنَ|عَنْ|قَالَ)", ln):
                inline_num_hits.append((idx0 + 1, p_int(im.group(1)), ln[max(0, im.start() - 30) : im.end() + 40]))
    print(f"\nInline hadith-number hits (mid-line): {len(inline_num_hits)}")
    for h in inline_num_hits[:20]:
        print("  ", h)

    # Check if any missing numbers appear in the raw text at all (e.g., inside <span>, no dash, OCR typo, etc.)
    if nums_seen and missing:
        print("\nProbing first 25 missing numbers in raw pages:")
        # Use meta number_pages if available
        num_pages_map = indexes.get("number_pages", {})
        inv_num_pages: dict[int, list[int]] = defaultdict(list)
        if isinstance(num_pages_map, dict):
            for p_str, n_val in num_pages_map.items():
                inv_num_pages[int(n_val)].append(int(p_str))
        # Also locate by neighbor numbers in nums_seen
        pos_by_num = {}
        for idx1, n_val, _, _ in nums_seen:
            pos_by_num.setdefault(n_val, idx1)
        for m_num in missing[:25]:
            p_hint = inv_num_pages.get(m_num)
            p_prev = pos_by_num.get(m_num - 1)
            p_next = pos_by_num.get(m_num + 1)
            search_lo = max(1, (p_prev or (p_hint[0] if p_hint else 1)) - 1)
            search_hi = min(len(pages), (p_next or (p_hint[0] if p_hint else search_lo + 2)) + 1)
            found_snip = ""
            for p_i in range(search_lo, search_hi + 1):
                txt = html.unescape(pages[p_i - 1].get("text") or "")
                # look for Arabic digits of m_num
                ar_d = str(m_num).translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
                idx_f = txt.find(ar_d)
                if idx_f != -1:
                    found_snip = f"p{p_i}: " + txt[max(0, idx_f - 25) : idx_f + 95].replace("\n", " // ")
                    break
            if not found_snip and p_prev:
                txt = html.unescape(pages[p_prev - 1].get("text") or "")
                found_snip = f"NO_DIGIT_NEAR p{p_prev}..p{search_hi}; p{p_prev} tail: " + txt[-120:].replace("\n", " // ")
            print(f"  missing #{m_num} (meta_p={p_hint}, prev_p={p_prev}, next_p={p_next}): {found_snip}")

    print("\n" + "=" * 72)
    print("5. COMPILER REMARKS, TAHWIL, ISNAD & VERDICT TAXONOMY")
    print("=" * 72)
    # Concatenate all pages to inspect [تعليق المحقق] verdict texts
    verdict_openings: Counter[str] = Counter()
    verdict_full_samples: dict[str, str] = {}
    verdict_count = 0
    taaliq_split_re = re.compile(
        r"(?:<span[^>]*>)?\s*\[\s*تعليق\s+المحقق\s*\]\s*(?:</span>)?\s*",
        re.IGNORECASE,
    )
    all_taaliq_bodies: list[tuple[int, str]] = []
    for idx0, pg in enumerate(pages):
        t = html.unescape(pg.get("text") or "")
        parts = taaliq_split_re.split(t)
        for chunk in parts[1:]:
            # up to next title span or next numbered line
            m_stop = re.search(
                r"\n\s*(?:<span\s+data-type=\"title\"|[٠-٩0-9]{1,5}\s*[-–—])",
                chunk,
            )
            vtxt = chunk[: m_stop.start()] if m_stop else chunk
            vclean = clean_raw_markup(vtxt, preserve_newlines=False)
            if vclean:
                all_taaliq_bodies.append((idx0 + 1, vclean))

    print(f"Extracted [تعليق المحقق] chunks: {len(all_taaliq_bodies)}")
    for p_i, vclean in all_taaliq_bodies:
        vnorm = normalize_ar(vclean)
        # First clause up to punctuation or first 6 words
        first_clause = re.split(r"[\.،؛:\(\[]", vclean)[0].strip()
        fc_norm = normalize_ar(first_clause)
        key = " ".join(fc_norm.split()[:6])
        verdict_openings[key] += 1
        if key not in verdict_full_samples:
            verdict_full_samples[key] = f"(p{p_i}) {vclean[:120]}"

    print("Top 50 [تعليق المحقق] opening patterns:")
    for k, cnt in verdict_openings.most_common(50):
        print(f"  {cnt:4d} | {k:45s} | ex: {verdict_full_samples[k][:85]}")

    # Check special patterns inside verdicts
    kw_checks = {
        "موقوف": r"موقوف",
        "مقطوع": r"مقطوع",
        "مرسل": r"مرسل",
        "منقطع": r"منقطع",
        "معضل": r"معضل",
        "معضلة/معلق": r"معلق",
        "صحيح لغيره": r"صحيح لغيره",
        "حسن لغيره": r"حسن لغيره",
        "بشواهده/شاهد": r"(?:بشواهد|شاهد|شواهد|يتقوي|تقوي)",
        "رجاله ثقات": r"رجاله ثقات",
        "ضعيف جدا": r"ضعيف جدا",
        "تالف/واه/موضوع/باطل/كذب/متروك/منكر": r"(?:تالف|واه|واهي|موضوع|باطل|كذب|متروك|منكر)",
        "صحيح": r"صحيح",
        "حسن": r"حسن",
        "جيد/قوي": r"(?:جيد|قوي)",
        "ضعيف": r"ضعيف",
        "إسناده كسابقه/انظر/تقدم": r"(?:كسابقه|ما قبله|تقدم|سلف|انظر|مثله|نحوه)",
        "الألباني/الترمذي/ابن حبان/الحاكم/البخاري/مسلم": r"(?:الالباني|الترمذي|ابن حبان|ابن خزيمه|الحاكم|البخاري|مسلم|الذهبي|الهيثمي|ابن حجر|النووي)",
        "حاشية/قال أبو محمد": r"قال ابو محمد",
    }
    print("\nKeyword hits across [تعليق المحقق] bodies:")
    for label, pat in kw_checks.items():
        rx = re.compile(pat)
        c = sum(1 for _, v in all_taaliq_bodies if rx.search(normalize_ar(v)))
        print(f"  {label:48s}: {c:5d}")

    # Check compiler remarks, tahwil, isnad verbs across full book
    full_norm_counts: Counter[str] = Counter()
    tahwil_hits = 0
    newline_sahabi_hits = 0
    ref_stub_hits = 0
    for pg in pages:
        t = html.unescape(pg.get("text") or "")
        cl = clean_raw_markup(t, preserve_newlines=True)
        nm = normalize_ar(cl)
        for label, pat in [
            ("قال ابو محمد", r"قال ابو محمد"),
            ("سيل/سئل ابو محمد", r"سيل ابو محمد"),
            ("قال الدارمي", r"قال الدارمي"),
            ("قال عبد الله", r"قال عبد الله"),
            ("قال ابو سعيد", r"قال ابو سعيد"),
            ("قال عيسي", r"قال عيسي"),
            ("اخبرنا", r"\bاخبرنا\b"),
            ("حدثنا", r"\bحدثنا\b"),
            ("انبانا", r"\bانبانا\b"),
            ("بمثله/نحوه/بهذا الاسناد", r"\b(?:بمثله|مثله|نحوه|بنحوه|بهذا الاسناد|باسناده)\b"),
        ]:
            full_norm_counts[label] += len(re.findall(pat, nm))
        tahwil_hits += len(re.findall(r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)[\s،.:؛\-]+(?:و?(?:حدثن|اخبرن|انبان|قال))", strip_diacritics(cl).translate(ARABIC_CHAR_MAP)))
        if re.search(r"\n\s*ع[ًٌٍَُِْ]*ن[ًٌٍَُِْ]*\s+", cl):
            newline_sahabi_hits += 1

    print("\nBook-wide structural counts:")
    for k, v in full_norm_counts.items():
        print(f"  {k:30s}: {v:6d}")
    print(f"  tahwil ('ح')                  : {tahwil_hits:6d}")
    print(f"  pages w/ newline 'عن ...'     : {newline_sahabi_hits:6d}")
    print(f"\nCompleted in {time.perf_counter() - t0:.2f}s")


if __name__ == "__main__":
    main()
