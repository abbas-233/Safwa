from __future__ import annotations

from collections import Counter
import html
import json
from pathlib import Path
import re
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.pipeline.base_parser import FOOTNOTE_SEP_RE, parse_arabic_int, split_page_footnote
from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    INLINE_PAGE_MARKER_RE,
    LIGATURE_MAP,
    LIGATURE_RE,
    clean_raw_markup,
    normalize_ar,
    strip_diacritics,
)

RAW_PATH = ROOT / "data" / "raw" / "1200.json"
META_PATH = ROOT / "data" / "raw" / "1200.meta.json"

HTML_TAG_RE = re.compile(r"<[^>]+>")
ENTITY_RE = re.compile(r"&[a-zA-Z0-9#]+;")
SPAN_TITLE_RE = re.compile(r'<span\s+data-type="title"([^>]*)>(.*?)</span>', re.DOTALL)
NUM_DASH_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*(?:(مكرر|م)\s*)?[-–—]\s*(.*)$")
NUM_SLASH_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*/\s*([٠-٩0-9]{1,2})\s*[-–—]\s*(.*)$")
NUM_BRACKET_RE = re.compile(r"^\s*\[\s*([٠-٩0-9]{1,5})\s*\]\s*(.*)$")
NUM_PAREN_RE = re.compile(r"^\s*\(\s*([٠-٩0-9]{1,5})\s*\)\s*(.*)$")
NUM_PG_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*⦗[٠-٩0-9]+⦘\s*(.*)$")
CARET_MARKER_RE = re.compile(r"\(\^([٠-٩0-9]{1,2})\)")
PAREN_MARKER_RE = re.compile(r"\(([٠-٩0-9]{1,2})\)")
STAR_MARKER_RE = re.compile(r"\(\*+\)")
BRACKET_REF_RE = re.compile(r"\[([٠-٩0-9]{1,2})\]")
DOT_FILLER_RE = re.compile(r"(?m)^\s*(?:[\.…]\s*){4,}\s*$")
TAHWIL_RE = re.compile(r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)(?:[\s،.:؛\-]+(?:و?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|ثنا|نا|قال)))")


def main() -> None:
    t0 = time.perf_counter()
    raw = json.loads(RAW_PATH.read_text(encoding="utf-8"))
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))

    pages = raw["pages"] if isinstance(raw, dict) and "pages" in raw else raw
    m_meta = meta.get("meta", {})
    indexes = meta.get("indexes", {})
    headings = indexes.get("headings", [])
    numbers = indexes.get("numbers", {})
    non_author = indexes.get("non_author", [])

    print("=" * 76)
    print("A1/A2 DIAGNOSTIC SCAN: Al-Mustadrak ala al-Sahihayn (1200 - Dar al-Minhaj)")
    print("=" * 76)
    print(f"Raw top keys: {list(raw.keys()) if isinstance(raw, dict) else type(raw)}")
    print(
        f"Meta info: id={m_meta.get('id')} name={m_meta.get('name')!r} "
        f"printed={m_meta.get('printed')} author_page_start={m_meta.get('author_page_start')}"
    )
    print(f"Indexes keys: {list(indexes.keys())}")
    print(
        f"Pages={len(pages)} | headings={len(headings)} | numbers={len(numbers)} "
        f"| number_max={indexes.get('number_max')} | non_author={len(non_author)}"
    )
    if non_author:
        print(f"non_author range: min={min(non_author)}, max={max(non_author)}, first10={non_author[:10]}, last10={non_author[-10:]}")

    # 1. Volume geometry
    vol_stats: dict[str, dict] = {}
    empty_pages = []
    none_page_idx = []
    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        vol = str(pg.get("vol"))
        pnum = pg.get("page")
        txt = str(pg.get("text") or "")
        if not txt.strip():
            empty_pages.append(idx1)
        if pnum is None:
            none_page_idx.append((idx1, vol, txt[:70].replace("\n", " / ")))
        st = vol_stats.setdefault(
            vol, {"count": 0, "first_idx": idx1, "last_idx": idx1, "first_pg": pnum, "last_pg": pnum}
        )
        st["count"] += 1
        st["last_idx"] = idx1
        st["last_pg"] = pnum

    print(f"\n--- 1. VOLUME GEOMETRY ({len(vol_stats)} vols, empty={len(empty_pages)}, pg=None={len(none_page_idx)}) ---")
    for v, st in vol_stats.items():
        print(
            f"  vol={v:>8} | pages={st['count']:>4} | idx1={st['first_idx']:>4}..{st['last_idx']:<4} "
            f"| printed={st['first_pg']}..{st['last_pg']}"
        )
    if none_page_idx:
        print("  pg=None samples (up to 10):")
        for item in none_page_idx[:10]:
            print(f"    idx1={item[0]} vol={item[1]}: {item[2]}")

    # 2. Headings analysis
    lvl_counts = Counter(h.get("level") for h in headings)
    print(f"\n--- 2. HEADINGS ({len(headings)} total) ---")
    print(f"  levels: {dict(sorted(lvl_counts.items()))}")
    print("  first 20 headings:")
    for h in headings[:20]:
        print(f"    p={h.get('page')} L{h.get('level')}: {str(h.get('title'))[:80]}")
    print("  headings around author_page_start (140..175):")
    for h in headings:
        if 140 <= int(h.get("page") or 0) <= 175:
            print(f"    p={h.get('page')} L{h.get('level')}: {str(h.get('title'))[:80]}")
    print("  last 10 headings:")
    for h in headings[-10:]:
        print(f"    p={h.get('page')} L{h.get('level')}: {str(h.get('title'))[:80]}")

    # 3. Markup, entities, ligatures, footnotes
    tag_counter: Counter[str] = Counter()
    entity_counter: Counter[str] = Counter()
    lig_counter: Counter[str] = Counter()
    inline_pg_count = 0
    fn_sep_pages = 0
    hr_pages = 0
    dot_filler_pages = 0
    caret_body_total = 0
    paren_body_total = 0
    star_body_total = 0
    fn_start_styles: Counter[str] = Counter()
    fn_eq_cont_pages = 0
    fn_no_marker_cont_pages = 0
    tahwil_count = 0
    double_bracket_count = 0
    slash_sep_count = 0

    non_auth_set = set(int(x) for x in non_author)
    author_start = int(m_meta.get("author_page_start") or 1)

    # Numbering & verdict signals on author pages
    dash_nums: list[tuple[int, int, str, str]] = []
    slash_nums: list[tuple[int, str, str]] = []
    bracket_nums: list[tuple[int, int, str]] = []
    paren_nums: list[tuple[int, int, str]] = []
    pg_nums: list[tuple[int, int, str]] = []
    span_outside_text_samples = []

    hakim_signals: Counter[str] = Counter()
    dhahabi_body_signals: Counter[str] = Counter()
    dhahabi_fn_signals: Counter[str] = Counter()
    taraddi_pages = 0

    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        txt = str(pg.get("text") or "")
        for t in HTML_TAG_RE.findall(txt):
            m_tag = re.match(r"<\s*(/?\s*[a-zA-Z0-9_-]+)(?:\s+data-type=\"([^\"]+)\")?", t)
            if m_tag:
                key = f"<{m_tag.group(1)}" + (f' data-type="{m_tag.group(2)}"' if m_tag.group(2) else "") + ">"
            else:
                key = t[:35]
            tag_counter[key] += 1
        for ent in ENTITY_RE.findall(txt):
            entity_counter[ent] += 1
        for lig in LIGATURE_RE.findall(txt):
            lig_counter[lig] += 1
        inline_pg_count += len(INLINE_PAGE_MARKER_RE.findall(txt))
        double_bracket_count += txt.count("[[")

        if idx1 < author_start or idx1 in non_auth_set:
            continue

        has_sep = bool(FOOTNOTE_SEP_RE.search(txt))
        if has_sep:
            fn_sep_pages += 1
        if "<hr" in txt.lower():
            hr_pages += 1
        if DOT_FILLER_RE.search(txt):
            dot_filler_pages += 1

        body, fn = split_page_footnote(txt)
        body_unesc = html.unescape(body)
        fn_unesc = html.unescape(fn)

        caret_body_total += len(CARET_MARKER_RE.findall(body_unesc))
        paren_body_total += len(PAREN_MARKER_RE.findall(body_unesc))
        star_body_total += len(STAR_MARKER_RE.findall(body_unesc))
        slash_sep_count += len(re.findall(r"(?<=\s)/(?=\s)", body_unesc))

        if any(c in body_unesc for c in "\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D"):
            taraddi_pages += 1

        body_unvoc = strip_diacritics(clean_raw_markup(body_unesc, preserve_newlines=True)).translate(ARABIC_CHAR_MAP)
        fn_unvoc = strip_diacritics(clean_raw_markup(fn_unesc, preserve_newlines=True)).translate(ARABIC_CHAR_MAP)

        tahwil_count += len(TAHWIL_RE.findall(body_unvoc))

        # Check footnote opening style
        if fn_unesc.strip():
            first_fn_ln = fn_unesc.strip().splitlines()[0].strip()
            if first_fn_ln.startswith("="):
                fn_eq_cont_pages += 1
            elif not re.match(r"^(?:\(\^[٠-٩0-9]+\)|\([٠-٩0-9]+\)|\[[٠-٩0-9]+\]|[٠-٩0-9]+\s*[-–—]|\(\*+\))", first_fn_ln):
                fn_no_marker_cont_pages += 1
            for fln in fn_unesc.splitlines():
                fln_s = fln.strip()
                if re.match(r"^\(\^[٠-٩0-9]{1,2}\)", fln_s):
                    fn_start_styles["(^N)"] += 1
                elif re.match(r"^\([٠-٩0-9]{1,2}\)", fln_s):
                    fn_start_styles["(N)"] += 1
                elif re.match(r"^\[\s*[٠-٩0-9]{1,2}\s*\]", fln_s):
                    fn_start_styles["[N]"] += 1
                elif re.match(r"^\(\*+\)", fln_s):
                    fn_start_styles["(*)"] += 1
                elif re.match(r"^[٠-٩0-9]{1,5}\s*[-–—]", fln_s):
                    fn_start_styles["N -"] += 1

        # Hakim & Dhahabi signals in body vs footnote
        for lbl, pat in (
            ("هذا حديث صحيح", r"هذا حديث صحيح"),
            ("صحيح على شرط الشيخين", r"صحيح علي شرط الشيخين"),
            ("صحيح على شرط البخاري", r"صحيح علي شرط البخاري"),
            ("صحيح على شرط مسلم", r"صحيح علي شرط مسلم"),
            ("صحيح الاسناد", r"صحيح الاسناد"),
            ("لم يخرجاه", r"لم يخرجاه"),
            ("الذهبي_في_المتن", r"الذهبي|التلخيص|تعليق"),
            ("قال_الحاكم_في_المتن", r"قال (?:الحاكم|ابو عبد الله)"),
            ("في_البخاري_او_مسلم_المتن", r"(?:في|اخرجه|رواه)\s+(?:البخاري|مسلم|الصحيحين)"),
        ):
            c = len(re.findall(pat, body_unvoc))
            if c:
                hakim_signals[lbl] += c

        for lbl, pat in (
            ("الذهبي", r"الذهبي"),
            ("التلخيص", r"التلخيص|تلخيص"),
            ("سكت عنه", r"سكت عنه"),
            ("وافقه", r"وافقه|علي شرط"),
            ("موضوع/باطل", r"\b(?:موضوع|باطل|كذب|اختلقه|وضعه)\b"),
            ("ضعيف/واه/منكر/ساقط/متروك", r"\b(?:ضعيف|واه|منكر|ساقط|متروك|تالف|معلول|منقطع|مرسل)\b"),
            ("في_البخاري/مسلم/خ/م", r"(?:في البخاري|في مسلم|اخرجه البخاري|اخرجه مسلم|اخرجه الشيخان|متفق عليه|خ\s+م|\bخ\b|\bم\b)"),
            ("قلت_في_الحاشية", r"\bقلت\s*:"),
            ("اسناده صحيح/حسن", r"(?:اسناده صحيح|حديث صحيح|اسناده حسن|حديث حسن|صحيح لغيره|حسن لغيره)"),
            ("اسناده ضعيف", r"(?:اسناده ضعيف|حديث ضعيف|ضعيف جدا|ضعيف الاسناد)"),
            ("موقوف/مقطوع", r"\b(?:موقوف|مقطوع)\b"),
        ):
            c = len(re.findall(pat, fn_unvoc))
            if c:
                dhahabi_fn_signals[lbl] += c

        # Line-by-line numbering scan
        for raw_ln in body_unesc.splitlines():
            ln = raw_ln.strip()
            if not ln:
                continue
            if "<span" in ln.lower():
                without_span = SPAN_TITLE_RE.sub("", ln).strip()
                if without_span and len(span_outside_text_samples) < 15:
                    span_outside_text_samples.append((idx1, ln[:120]))
                continue
            m_sl = NUM_SLASH_RE.match(ln)
            if m_sl:
                slash_nums.append((idx1, f"{m_sl.group(1)}/{m_sl.group(2)}", m_sl.group(3)[:60]))
                continue
            m_d = NUM_DASH_RE.match(ln)
            if m_d:
                num_int = parse_arabic_int(m_d.group(1))
                if num_int is not None:
                    dash_nums.append((idx1, num_int, m_d.group(2) or "", m_d.group(3)[:60]))
                continue
            m_pg = NUM_PG_RE.match(ln)
            if m_pg:
                num_int = parse_arabic_int(m_pg.group(1))
                if num_int is not None:
                    pg_nums.append((idx1, num_int, m_pg.group(2)[:60]))
                continue
            m_br = NUM_BRACKET_RE.match(ln)
            if m_br:
                num_int = parse_arabic_int(m_br.group(1))
                if num_int is not None:
                    bracket_nums.append((idx1, num_int, m_br.group(2)[:60]))
                continue
            m_pr = NUM_PAREN_RE.match(ln)
            if m_pr:
                num_int = parse_arabic_int(m_pr.group(1))
                if num_int is not None:
                    paren_nums.append((idx1, num_int, m_pr.group(2)[:60]))

    print(f"\n--- 3. MARKUP, ENTITIES, LIGATURES & FOOTNOTES ---")
    print(f"  HTML tags: {dict(tag_counter.most_common(15))}")
    print(f"  Entities: {dict(entity_counter.most_common(15))}")
    print(f"  Ligatures (total={sum(lig_counter.values())}): { {f'{k}(U+{ord(k):04X})': v for k, v in lig_counter.most_common(15)} }")
    print(f"  inline_pg ⦗...⦘={inline_pg_count} | [[ count={double_bracket_count} | standalone /={slash_sep_count}")
    print(f"  Author pages (idx >= {author_start}, non_auth excluded):")
    print(f"    fn_sep_pages={fn_sep_pages} | hr_pages={hr_pages} | dot_filler_pages={dot_filler_pages}")
    print(f"    body markers: (^N)={caret_body_total}, (N)={paren_body_total}, (*)={star_body_total}")
    print(f"    fn start styles: {dict(fn_start_styles.most_common())}")
    print(f"    fn_eq_cont_pages={fn_eq_cont_pages} | fn_no_marker_cont_pages={fn_no_marker_cont_pages}")
    print(f"    taraddi_pages={taraddi_pages} | tahwil_count={tahwil_count}")
    print(f"  <span> lines with extra text outside span ({len(span_outside_text_samples)} sampled):")
    for p_i, s in span_outside_text_samples[:10]:
        print(f"    p={p_i}: {s}")

    print(f"\n--- 4. NUMBERING GEOMETRY (Author pages) ---")
    print(f"  dash_nums={len(dash_nums)} | slash_nums={len(slash_nums)} | pg_nums={len(pg_nums)} | bracket_nums={len(bracket_nums)} | paren_nums={len(paren_nums)}")
    if dash_nums:
        vals = [x[1] for x in dash_nums]
        c_vals = Counter(vals)
        max_v = max(vals)
        min_v = min(vals)
        print(f"  dash_nums min={min_v}, max={max_v}, unique={len(c_vals)}, first5={[(x[0], x[1]) for x in dash_nums[:5]]}, last5={[(x[0], x[1]) for x in dash_nums[-5:]]}")
        dups = [(k, v) for k, v in c_vals.items() if v > 1]
        print(f"  duplicate dash_nums: count={len(dups)}, sample={sorted(dups)[:15]}")
        upper = min(max_v, 9500)
        missing = [n for n in range(1, upper + 1) if n not in c_vals]
        print(f"  missing in 1..{upper}: count={len(missing)}, first25={missing[:25]}, last15={missing[-15:]}")
        # Check out-of-order jumps
        jumps = []
        for i in range(1, len(dash_nums)):
            prev_n = dash_nums[i - 1][1]
            cur_n = dash_nums[i][1]
            if cur_n != prev_n + 1:
                jumps.append((dash_nums[i][0], prev_n, cur_n, dash_nums[i][3][:40]))
        print(f"  non-consecutive jumps: count={len(jumps)}, first20={jumps[:20]}")
    if slash_nums:
        print(f"  slash_nums samples: {slash_nums[:10]}")
    if pg_nums:
        print(f"  pg_nums samples: {pg_nums[:10]}")
    if bracket_nums:
        print(f"  bracket_nums samples: {bracket_nums[:10]}")
    if paren_nums:
        print(f"  paren_nums samples: {paren_nums[:10]}")

    print(f"\n--- 5. HAKIM & DHAHABI / MINHAJ SIGNALS ---")
    print(f"  Body signals: {dict(hakim_signals.most_common())}")
    print(f"  Footnote signals: {dict(dhahabi_fn_signals.most_common())}")

    # 6. Show 6 short representative author page structures (first 180 chars of body & fn)
    print(f"\n--- 6. SAMPLE AUTHOR PAGES (Compact Skeletons) ---")
    sample_pages = [153, 154, 155, 500, 2000, 4500, 6379, 6380, 6381]
    for sp in sample_pages:
        if 1 <= sp <= len(pages):
            pg = pages[sp - 1]
            b, f = split_page_footnote(html.unescape(str(pg.get("text") or "")))
            print(f"  [p={sp} vol={pg.get('vol')} pg={pg.get('page')}]")
            print(f"    BODY({len(b)}c): {b[:260].replace(chr(10), ' | ')}")
            print(f"    FN  ({len(f)}c): {f[:260].replace(chr(10), ' | ')}")

    print(f"\nDone in {time.perf_counter() - t0:.2f}s")


if __name__ == "__main__":
    main()
