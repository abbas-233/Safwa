from __future__ import annotations

from collections import Counter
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

RAW_PATH = ROOT / "data" / "raw" / "22804.json"
META_PATH = ROOT / "data" / "raw" / "22804.meta.json"

HTML_TAG_RE = re.compile(r"<[^>]+>")
ENTITY_RE = re.compile(r"&[a-zA-Z0-9#]+;")
SPAN_TITLE_RE = re.compile(r'<span\s+data-type="title"([^>]*)>(.*?)</span>', re.DOTALL)
NUM_LINE_RE = re.compile(r"^[\s\[\(]*([0-9٠-٩]{1,5})\s*(?:(مكرر|م)\s*)?([-–—/.)\]])")
ANY_LEADING_NUM_RE = re.compile(r"^[\s\[\(«\"]*([0-9٠-٩]{1,5})\b")
STAR_FN_RE = re.compile(r"\(\*+\)")
BRACKET_NOTE_RE = re.compile(r"\[[^\]]{1,60}\]")
QULTU_RE = re.compile(r"(?:^|[\s،.:؛\-()\[\]])(?:و\s*)?قلت\s*:")
TAHWIL_RE = re.compile(r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)(?:[\s،.:؛\-]+(?:و?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|ثنا|نا|قال)))")

MUSNAD_AUTHORS = [
    ("مسدد", re.compile(r"\b(?:و\s*)?(?:قال|قَالَ)\s+مُسَدَّد|مسدد")),
    ("ابو يعلى", re.compile(r"ابو\s+يعلي")),
    ("اسحاق", re.compile(r"اسحاق(?:\s+بن\s+راهويه)?")),
    ("الحارث", re.compile(r"الحارث(?:\s+بن\s+ابي\s+اسامه)?")),
    ("ابن ابي شيبة", re.compile(r"(?:ابو\s+بكر\s+بن\s+ابي\s+شيبه|ابن\s+ابي\s+شيبه|ابو\s+بكر)")),
    ("الطيالسي", re.compile(r"(?:ابو\s+داود\s+)?الطيالسي")),
    ("الحميدي", re.compile(r"الحميدي")),
    ("ابن ابي عمر", re.compile(r"ابن\s+ابي\s+عمر")),
    ("احمد بن منيع", re.compile(r"احمد\s+بن\s+منيع")),
    ("عبد بن حميد", re.compile(r"عبد\s+بن\s+حميد")),
    ("البزار", re.compile(r"البزار")),
    ("البوصيري", re.compile(r"البوصيري")),
]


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

    print("=" * 72)
    print("A1/A2 DIAGNOSTIC SCAN: Al-Matalib al-Aliyah (22804)")
    print("=" * 72)
    print(f"Raw top keys: {list(raw.keys()) if isinstance(raw, dict) else type(raw)}")
    print(f"Meta keys: {list(m_meta.keys())}")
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
        print(f"non_author sample (first 15 / last 15): {non_author[:15]} ... {non_author[-15:]}")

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
            none_page_idx.append((idx1, vol, txt[:80].replace("\n", " / ")))
        st = vol_stats.setdefault(
            vol, {"count": 0, "first_idx": idx1, "last_idx": idx1, "first_pg": pnum, "last_pg": pnum}
        )
        st["count"] += 1
        st["last_idx"] = idx1
        st["last_pg"] = pnum

    print(f"\n--- VOLUME GEOMETRY ({len(vol_stats)} vols, empty_pages={len(empty_pages)}, pg=None={len(none_page_idx)}) ---")
    for v, st in vol_stats.items():
        print(
            f"  vol={v:>4} | pages={st['count']:>4} | idx1={st['first_idx']:>4}..{st['last_idx']:<4} "
            f"| printed={st['first_pg']}..{st['last_pg']}"
        )
    if none_page_idx:
        print("  pg=None samples (up to 15):")
        for item in none_page_idx[:15]:
            print(f"    idx1={item[0]} vol={item[1]}: {item[2]}")

    # 2. Headings analysis
    lvl_counts = Counter(h.get("level") for h in headings)
    print(f"\n--- HEADINGS ({len(headings)} total) ---")
    print(f"  levels: {dict(sorted(lvl_counts.items()))}")
    print("  first 15 headings:")
    for h in headings[:15]:
        print(f"    p={h.get('page')} L{h.get('level')}: {h.get('title')}")
    print("  last 10 headings:")
    for h in headings[-10:]:
        print(f"    p={h.get('page')} L{h.get('level')}: {h.get('title')}")

    # 3. Markup, entities, ligatures, footnotes
    tag_counter: Counter[str] = Counter()
    entity_counter: Counter[str] = Counter()
    lig_counter: Counter[str] = Counter()
    inline_pg_count = 0
    fn_sep_pages = []
    span_title_count = 0
    span_with_extra_text_pages = []
    hr_count = 0
    star_fn_count = 0

    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        txt = str(pg.get("text") or "")
        for t in HTML_TAG_RE.findall(txt):
            # normalize tag name + data-type
            m_tag = re.match(r"<\s*(/?\s*[a-zA-Z0-9_-]+)(?:\s+data-type=\"([^\"]+)\")?", t)
            if m_tag:
                key = f"<{m_tag.group(1)}" + (f' data-type="{m_tag.group(2)}"' if m_tag.group(2) else "") + ">"
            else:
                key = t[:30]
            tag_counter[key] += 1
        for ent in ENTITY_RE.findall(txt):
            entity_counter[ent] += 1
        for lig in LIGATURE_RE.findall(txt):
            lig_counter[lig] += 1
        inline_pg_count += len(INLINE_PAGE_MARKER_RE.findall(txt))
        star_fn_count += len(STAR_FN_RE.findall(txt))
        if FOOTNOTE_SEP_RE.search(txt):
            body, fn = split_page_footnote(txt)
            fn_sep_pages.append((idx1, pg.get("vol"), pg.get("page"), len(body), len(fn), fn[:120].replace("\n", " / ")))
        spans = list(SPAN_TITLE_RE.finditer(txt))
        span_title_count += len(spans)
        if spans:
            rem = SPAN_TITLE_RE.sub("", txt).strip()
            if rem and not NUM_LINE_RE.match(rem):
                span_with_extra_text_pages.append((idx1, len(spans), rem[:100].replace("\n", " / ")))

    print("\n--- MARKUP, ENTITIES, LIGATURES, FOOTNOTES ---")
    print(f"  HTML tags: {tag_counter.most_common(20)}")
    print(f"  Entities: {entity_counter.most_common(15)}")
    print(f"  Inline page markers ⦗...⦘: {inline_pg_count}")
    print(f"  Star markers (*): {star_fn_count}")
    print(f"  Footnote sep (_____) pages: {len(fn_sep_pages)}")
    for item in fn_sep_pages[:15]:
        print(f"    fn p={item[0]} (v{item[1]} pg{item[2]}) body={item[3]} fn={item[4]}: {item[5]}")
    print(f"  Ligatures total={sum(lig_counter.values())}: " + ", ".join(f"{k}({ord(k):04X})={v}" for k, v in lig_counter.most_common(15)))
    print(f"  Span titles total={span_title_count} | pages with non-numbered remainder after span: {len(span_with_extra_text_pages)}")
    for item in span_with_extra_text_pages[:15]:
        print(f"    span-rem p={item[0]} (n_spans={item[1]}): {item[2]}")

    # 4. Numbering mechanics across all pages
    sep_counter: Counter[str] = Counter()
    num_entries: list[tuple[int, int, str, str, str]] = []  # (idx1, num_int, mod, sep, line_preview)
    unnumbered_non_title_pages = []
    pages_with_multiple_nums = 0
    multi_num_dist: Counter[int] = Counter()
    line_openers_after_num: Counter[str] = Counter()
    musnad_mentions: Counter[str] = Counter()
    qultu_count = 0
    tahwil_count = 0
    isnad_verb_count = 0
    marfu_indicator_pages = 0

    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        txt = str(pg.get("text") or "")
        body, _ = split_page_footnote(txt)
        clean_body = clean_raw_markup(body, preserve_newlines=True)
        norm_body = strip_diacritics(body).translate(ARABIC_CHAR_MAP)

        if QULTU_RE.search(norm_body):
            qultu_count += len(QULTU_RE.findall(norm_body))
        if TAHWIL_RE.search(norm_body):
            tahwil_count += len(TAHWIL_RE.findall(norm_body))

        body_no_spans = SPAN_TITLE_RE.sub("", body)
        clean_no_spans = clean_raw_markup(body_no_spans, preserve_newlines=True)
        nums_on_page = 0
        for line in clean_no_spans.splitlines():
            line_s = line.strip()
            if not line_s:
                continue
            m = NUM_LINE_RE.match(line_s)
            if m:
                n_val = parse_arabic_int(m.group(1))
                mod = m.group(2) or ""
                sep = m.group(3)
                if n_val is not None and 1 <= n_val <= 6000:
                    sep_counter[sep + (f" ({mod})" if mod else "")] += 1
                    num_entries.append((idx1, n_val, mod, sep, line_s[:130]))
                    nums_on_page += 1
                    rest = line_s[m.end():].strip()
                    rest_norm = normalize_ar(rest)
                    first3 = " ".join(rest_norm.split()[:3])
                    if first3:
                        line_openers_after_num[first3] += 1
                    if re.search(r"\b(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|ثنا|نا)\b", rest_norm[:120]):
                        isnad_verb_count += 1
                    for label, pat in MUSNAD_AUTHORS:
                        if pat.search(rest_norm[:80]):
                            musnad_mentions[label] += 1
                            break

        multi_num_dist[nums_on_page] += 1
        if nums_on_page > 1:
            pages_with_multiple_nums += 1
        elif nums_on_page == 0 and clean_no_spans.strip():
            unnumbered_non_title_pages.append((idx1, pg.get("vol"), pg.get("page"), clean_no_spans[:130].replace("\n", " / ")))

    nums_list = [e[1] for e in num_entries]
    num_counts = Counter(nums_list)
    dups = sorted((n, c) for n, c in num_counts.items() if c > 1)
    max_num = max(nums_list) if nums_list else 0
    min_num = min(nums_list) if nums_list else 0
    unique_nums = set(nums_list)
    missing_nums = [n for n in range(1, max_num + 1) if n not in unique_nums]

    # Detect out-of-order jumps
    jumps = []
    prev_n = 0
    for idx1, n_val, mod, sep, prev in num_entries:
        if prev_n > 0 and (n_val < prev_n or n_val > prev_n + 5):
            jumps.append((idx1, prev_n, n_val, mod, prev[:90]))
        prev_n = n_val

    print("\n--- NUMBERING MECHANICS ---")
    print(f"  Total matched numbered lines: {len(num_entries)} | unique={len(unique_nums)} | range={min_num}..{max_num}")
    print(f"  Separator patterns: {sep_counter.most_common(15)}")
    print(f"  Numbers per page dist: {dict(sorted(multi_num_dist.items()))}")
    print(f"  Duplicate numbers ({len(dups)}): {dups[:25]}")
    print(f"  Missing numbers in 1..{max_num} ({len(missing_nums)}): {missing_nums[:35]}")
    print(f"  Out-of-order / big jumps ({len(jumps)}):")
    for j in jumps[:25]:
        print(f"    p={j[0]}: {j[1]} -> {j[2]} ({j[3]}) | {j[4]}")
    print(f"  Unnumbered non-title pages: {len(unnumbered_non_title_pages)}")
    print("  First 15 unnumbered non-title pages:")
    for item in unnumbered_non_title_pages[:15]:
        print(f"    p={item[0]} (v{item[1]} pg{item[2]}): {item[3]}")
    print("  Last 10 unnumbered non-title pages:")
    for item in unnumbered_non_title_pages[-10:]:
        print(f"    p={item[0]} (v{item[1]} pg{item[2]}): {item[3]}")

    print("\n--- OPENERS, MUSNAD SOURCES, ISNAD & IBN HAJAR COMMENTARY ---")
    print(f"  Top 25 openers after number:")
    for k, v in line_openers_after_num.most_common(25):
        print(f"    {v:>5} : {k}")
    print(f"  Musnad source mentions in first 80 chars of numbered lines: {musnad_mentions.most_common()}")
    print(f"  Numbered lines with isnad verbs in first 120 chars: {isnad_verb_count}/{len(num_entries)}")
    print(f"  Qultu ('قلت:') occurrences: {qultu_count} | Tahwil ('ح') occurrences: {tahwil_count}")

    # 5. Inspect early pages (1..15) and last pages (-5..) briefly
    print("\n--- FIRST 12 PAGES SNAPSHOT ---")
    for idx1 in range(1, min(13, len(pages) + 1)):
        pg = pages[idx1 - 1]
        s = str(pg.get("text") or "").replace("\n", " \\n ")[:160]
        print(f"  p={idx1} (v{pg.get('vol')} pg{pg.get('page')}): {s}")

    print("\n--- LAST 8 PAGES SNAPSHOT ---")
    for idx1 in range(max(1, len(pages) - 7), len(pages) + 1):
        pg = pages[idx1 - 1]
        s = str(pg.get("text") or "").replace("\n", " \\n ")[:160]
        print(f"  p={idx1} (v{pg.get('vol')} pg{pg.get('page')}): {s}")

    # 6. Inspect 5 evenly spaced sample numbered entries
    print("\n--- 5 SAMPLE NUMBERED ENTRIES ---")
    if num_entries:
        for pos in [0, len(num_entries) // 4, len(num_entries) // 2, (3 * len(num_entries)) // 4, len(num_entries) - 1]:
            idx1, n_val, mod, sep, _ = num_entries[pos]
            txt = str(pages[idx1 - 1].get("text") or "").replace("\n", " \\n ")
            print(f"  [pos={pos} p={idx1} #{n_val}] {txt[:320]}")

    print(f"\nScan completed in {time.perf_counter() - t0:.2f}s")


if __name__ == "__main__":
    main()
