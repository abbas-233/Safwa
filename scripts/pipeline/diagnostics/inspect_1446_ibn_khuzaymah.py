"""Stage A (A1/A2) comprehensive in-memory structural diagnostic for Sahih Ibn Khuzaymah (1446).

Reads data/raw/1446.json and data/raw/1446.meta.json purely in memory (0 tokens of raw text
dumped) and prints a concise engineering summary covering:
  1. Volume & page geometry, intro/non-author boundaries, and meta indexes.
  2. HTML tags (<span data-type="title">, <s0>, etc.), entities, page markers ⦗...⦘, ligatures.
  3. Numbering architecture, gaps, duplicates, OCR anomalies, and unnumbered pages.
  4. Editor commentary blocks (<s0>, footnotes, 'قال الأعظمي', 'قال الألباني', '(ناصر)').
  5. Imam Ibn Khuzaymah's inline fiqh/hadith commentary ('قال أبو بكر:', 'قال المؤلف:', etc.).
  6. Isnad structure, Tahwil ('ح'), Taraddi markers, and narration-type signals.
"""
from __future__ import annotations

from collections import Counter
import html
import json
from pathlib import Path
import re
import time

from scripts.pipeline.common_arabic import ARABIC_CHAR_MAP, normalize_ar, strip_diacritics
from scripts.pipeline.common_models import RAW_DIR

BOOK_ID = 1446


def main() -> None:
    t0 = time.perf_counter()
    raw_path = RAW_DIR / f"{BOOK_ID}.json"
    meta_path = RAW_DIR / f"{BOOK_ID}.meta.json"

    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    pages = raw["pages"] if isinstance(raw, dict) and "pages" in raw else raw
    m_meta = meta.get("meta", {})
    indexes = meta.get("indexes", {})
    headings = indexes.get("headings", [])
    numbers = indexes.get("numbers", {})
    non_author = indexes.get("non_author", [])

    print("=" * 72)
    print(f"SAHIH IBN KHUZAYMAH ({BOOK_ID}) — IN-MEMORY DIAGNOSTIC REPORT")
    print("=" * 72)
    print(f"Raw JSON keys: {list(raw.keys()) if isinstance(raw, dict) else type(raw)}")
    print(f"Total pages: {len(pages):,} | Empty pages: {sum(1 for p in pages if not (p.get('text') or '').strip())}")
    print(
        f"Meta: id={m_meta.get('id')}, name={m_meta.get('name')!r}, "
        f"printed={m_meta.get('printed')}, author_page_start={m_meta.get('author_page_start')}"
    )
    print(
        f"Indexes keys: {list(indexes.keys())} | headings={len(headings):,} | "
        f"numbers={len(numbers) if isinstance(numbers, (list, dict)) else numbers} | "
        f"number_max={indexes.get('number_max')} | non_author={len(non_author)}"
    )

    # 1. Volume geometry
    vol_stats: dict[str, dict[str, int | None]] = {}
    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        v = str(pg.get("vol"))
        pnum = pg.get("page")
        if v not in vol_stats:
            vol_stats[v] = {"count": 0, "first_idx": idx1, "last_idx": idx1, "first_pg": pnum, "last_pg": pnum}
        vol_stats[v]["count"] = (vol_stats[v]["count"] or 0) + 1
        vol_stats[v]["last_idx"] = idx1
        vol_stats[v]["last_pg"] = pnum

    print("\n--- 1. Volume Geometry ---")
    for v, st in vol_stats.items():
        print(
            f"  vol={v!r}: pages={st['count']:,} | idx1={st['first_idx']}..{st['last_idx']} | "
            f"printed_pg={st['first_pg']}..{st['last_pg']}"
        )

    # Heading levels & first/last headings
    lvl_counts = Counter(h.get("level") for h in headings)
    print(f"\nHeading levels: {dict(lvl_counts)}")
    print("First 12 headings:")
    for h in headings[:12]:
        print(f"  p={h.get('page')} L{h.get('level')}: {str(h.get('title'))[:80]}")
    print("Last 5 headings:")
    for h in headings[-5:]:
        print(f"  p={h.get('page')} L{h.get('level')}: {str(h.get('title'))[:80]}")

    # 2. Markup, tags, entities, footnotes, ligatures
    tag_re = re.compile(r"</?([a-zA-Z0-9_-]+)(?:\s[^>]*)?>")
    entity_re = re.compile(r"&[a-zA-Z#0-9]+;")
    pg_marker_re = re.compile(r"⦗[^⦘]*⦘")
    fn_sep_re = re.compile(r"_{5,}")
    lig_re = re.compile(r"[\uFD40-\uFDFF]")
    s0_re = re.compile(r"<s0>(.*?)</s0>", re.DOTALL | re.IGNORECASE)
    title_span_re = re.compile(r'<span\s+data-type="title"[^>]*>(.*?)</span>', re.DOTALL | re.IGNORECASE)

    tag_counts: Counter[str] = Counter()
    entity_counts: Counter[str] = Counter()
    lig_counts: Counter[str] = Counter()
    pg_markers = 0
    fn_seps = 0
    s0_blocks: list[tuple[int, str]] = []
    double_brackets = 0
    star_markers = 0
    paren_markers = 0
    slash_markers = 0
    bracket_num_refs = 0

    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        txt = str(pg.get("text") or "")
        for m in tag_re.finditer(txt):
            tag_counts[m.group(1).lower()] += 1
        for m in entity_re.finditer(txt):
            entity_counts[m.group(0)] += 1
        pg_markers += len(pg_marker_re.findall(txt))
        if fn_sep_re.search(txt):
            fn_seps += 1
        for m in lig_re.finditer(txt):
            lig_counts[m.group(0)] += 1
        for m in s0_re.finditer(txt):
            s0_blocks.append((idx1, m.group(1).strip()))
        double_brackets += txt.count("[[")
        star_markers += len(re.findall(r"\(\s*\*+\s*\)", txt))
        paren_markers += len(re.findall(r"\([٠-٩0-9]{1,2}\)", txt))
        slash_markers += len(re.findall(r"\s/\s", txt))
        bracket_num_refs += len(re.findall(r"\[\s*[٠-٩0-9]{1,2}\s*\]", txt))

    print("\n--- 2. Markup, Entities & Markers ---")
    print(f"  HTML tags (open+close): {dict(tag_counts.most_common(15))}")
    print(f"  HTML entities: {dict(entity_counts.most_common(10))}")
    print(f"  Page markers ⦗...⦘: {pg_markers:,} | Footnote sep '_____': {fn_seps}")
    print(f"  '[[': {double_brackets} | '(*)': {star_markers} | '(N)': {paren_markers} | ' / ': {slash_markers} | '[N]': {bracket_num_refs}")
    print(f"  Ligatures: { {repr(k): v for k, v in lig_counts.most_common(12)} }")

    # 3. <s0> blocks & editor verdict patterns
    print(f"\n--- 3. <s0> Blocks & Grading Signals (total <s0>={len(s0_blocks):,}) ---")
    s0_azami = 0
    s0_albani = 0
    s0_both = 0
    s0_neither = 0
    s0_naser = 0
    for _, content in s0_blocks:
        n = normalize_ar(content)
        has_az = "الاعظمي" in n
        has_al = "الالباني" in n
        if "ناصر" in n:
            s0_naser += 1
        if has_az and has_al:
            s0_both += 1
        elif has_az:
            s0_azami += 1
        elif has_al:
            s0_albani += 1
        else:
            s0_neither += 1
    print(
        f"  <s0> breakdown: Azami-only={s0_azami:,} | Albani-only={s0_albani:,} | "
        f"Both={s0_both:,} | Neither={s0_neither:,} | contains 'ناصر'={s0_naser:,}"
    )

    # Check occurrences of الأعظمي / الألباني OUTSIDE <s0> as well
    out_azami = 0
    out_albani = 0
    out_naser = 0
    for idx0, pg in enumerate(pages):
        txt = s0_re.sub(" ", str(pg.get("text") or ""))
        n = normalize_ar(txt)
        if "الاعظمي" in n:
            out_azami += 1
        if "الالباني" in n:
            out_albani += 1
        if "ناصر" in n:
            out_naser += 1
    print(f"  Outside <s0> pages mentioning: الأعظمي={out_azami} | الألباني={out_albani} | ناصر={out_naser}")

    # 4. Numbered lines & numbering spectrum
    num_dash_re = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*(?:(مكرر|م)\s*)?[-–—]\s*(.*)$")
    num_paren_re = re.compile(r"^\s*\(\s*([٠-٩0-9]{1,5})\s*\)\s*(.*)$")
    num_bracket_re = re.compile(r"^\s*\[\s*([٠-٩0-9]{1,5})\s*\]\s*(.*)$")
    num_space_re = re.compile(r"^\s*([٠-٩0-9]{1,5})\s+([^\d٠-٩\-–—].*)$")

    dash_nums: list[tuple[int, int, str]] = []
    bracket_nums: list[tuple[int, int, str]] = []
    paren_nums: list[tuple[int, int, str]] = []
    qala_abu_bakr_lines = 0
    tahwil_count = 0
    first_15_pages_preview: list[tuple[int, str]] = []

    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        raw_txt = html.unescape(str(pg.get("text") or ""))
        if idx1 <= 15:
            first_15_pages_preview.append((idx1, raw_txt.replace("\n", " | ")[:140]))
        no_s0 = s0_re.sub("", raw_txt)
        for line in no_s0.splitlines():
            ls = line.strip()
            if not ls:
                continue
            if "<span" in ls and 'data-type="title"' in ls:
                continue
            n_ls = normalize_ar(ls)
            if re.match(r"^(?:و\s*)?قال\s+ابو\s+بكر\b", n_ls):
                qala_abu_bakr_lines += 1
            if re.search(r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)[\s،.:؛\-]+(?:و?(?:حدثن|اخبرن|انبان|ثنا|نا))", n_ls):
                tahwil_count += 1
            m = num_dash_re.match(ls)
            if m:
                val = int(m.group(1).translate(ARABIC_CHAR_MAP))
                dash_nums.append((idx1, val, m.group(3)[:60]))
                continue
            m2 = num_bracket_re.match(ls)
            if m2:
                val = int(m2.group(1).translate(ARABIC_CHAR_MAP))
                bracket_nums.append((idx1, val, m2.group(2)[:60]))
                continue
            m3 = num_paren_re.match(ls)
            if m3:
                val = int(m3.group(1).translate(ARABIC_CHAR_MAP))
                paren_nums.append((idx1, val, m3.group(2)[:60]))

    print("\n--- 4. Numbering & Imam Ibn Khuzaymah Commentary ---")
    print(f"  Dash-numbered lines ('N -'): {len(dash_nums):,}")
    print(f"  Bracket-numbered lines ('[N]'): {len(bracket_nums):,}")
    print(f"  Paren-numbered lines ('(N)'): {len(paren_nums):,}")
    print(f"  Lines starting with 'قال أبو بكر': {qala_abu_bakr_lines:,}")
    print(f"  Tahwil ('ح') occurrences: {tahwil_count:,}")

    if dash_nums:
        vals = [v for _, v, _ in dash_nums]
        print(f"  Dash min={min(vals)}, max={max(vals)}, unique={len(set(vals)):,}")
        c_vals = Counter(vals)
        dups = [(k, v) for k, v in sorted(c_vals.items()) if v > 1]
        print(f"  Duplicate dash numbers: {len(dups)} | sample={dups[:15]}")
        max_expected = indexes.get("number_max") or max(vals)
        gaps = [x for x in range(1, max_expected + 1) if x not in c_vals]
        print(f"  Gaps in 1..{max_expected}: {len(gaps)} | first 30={gaps[:30]}")
        print(f"  First 5 dash nums: {[(p, v) for p, v, _ in dash_nums[:5]]}")
        print(f"  Last 5 dash nums: {[(p, v) for p, v, _ in dash_nums[-5:]]}")

    print("\n--- 5. First 15 Pages Preview ---")
    for p, snip in first_15_pages_preview:
        print(f"  p={p:2d}: {snip}")

    print("\n--- 6. Sample <s0> Blocks (5 Azami, 5 Albani, 5 Both, 5 Neither) ---")
    buckets: dict[str, list[tuple[int, str]]] = {"az": [], "al": [], "both": [], "neither": []}
    for p, content in s0_blocks:
        n = normalize_ar(content)
        has_az = "الاعظمي" in n
        has_al = "الالباني" in n
        k = "both" if (has_az and has_al) else ("az" if has_az else ("al" if has_al else "neither"))
        if len(buckets[k]) < 5:
            buckets[k].append((p, content.replace("\n", " | ")[:140]))
    for k, items in buckets.items():
        print(f"  [{k}]:")
        for p, s in items:
            print(f"    p={p}: {s}")

    print(f"\nElapsed: {time.perf_counter() - t0:.2f}s")


if __name__ == "__main__":
    main()
