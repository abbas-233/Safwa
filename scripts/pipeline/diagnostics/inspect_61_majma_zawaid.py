"""In-memory structural forensic diagnostic for Majma' al-Zawa'id (turath_id=61).

Inspects data/raw/61.json and data/raw/61.meta.json in memory (0 LLM tokens on raw text)
and prints a comprehensive structural report covering:
1. File keys, meta, volume/page geometry, cover/intro/non-author pages.
2. HTML tags, entities, inline page markers, footnote separators, Unicode ligatures.
3. Numbering formats, min/max, gaps, duplicates, multi-hadith pages, unnumbered pages.
4. Heading hierarchy (levels, titles, title-span edge cases, inline headings).
5. Opening patterns (عن <صحابي>, وعنه/وعنها/وعنهما/وعنهم, isnad prefixes, قيل/قال).
6. Trailing Haythami clauses (رواه ...), source distributions, is_ahmad_only patterns.
7. Marginal / editorial notes ((*), [..], footnotes _________, etc.).
8. Haythami inline grading verdict taxonomy & frequency distribution.
9. Narration-type signals (marfu, qudsi, mawquf, maqtu, muallaq) & pointer stubs.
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

WS = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(WS))

from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    LIGATURE_MAP,
    clean_raw_markup,
    normalize_ar,
    strip_diacritics,
)


def p_int(s: str) -> int:
    return int(s.translate(ARABIC_CHAR_MAP))


def main() -> None:
    t0 = time.perf_counter()
    raw_path = WS / "data" / "raw" / "61.json"
    meta_path = WS / "data" / "raw" / "61.meta.json"
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    pages = raw["pages"]
    meta_info = meta.get("meta", {})
    indexes = meta.get("indexes", {})

    print("=" * 80)
    print("MAJMA' AL-ZAWA'ID (61) — STRUCTURAL FORENSIC REPORT (PART 1)")
    print("=" * 80)
    print(f"Raw keys: {list(raw.keys())} | Total pages: {len(pages):,}")
    print(f"Meta keys: {list(meta.keys())}")
    print(
        f"Meta info: id={meta_info.get('id')}, name={meta_info.get('name')!r}, "
        f"printed={meta_info.get('printed')}, author_page_start={meta_info.get('author_page_start')}"
    )
    print(
        f"Indexes keys: {list(indexes.keys())} | headings={len(indexes.get('headings', [])):,} | "
        f"non_author={len(indexes.get('non_author', [])):,} | "
        f"number_max={indexes.get('number_max')} | numbers_len={len(indexes.get('numbers', {})):,} | "
        f"number_pages_len={len(indexes.get('number_pages', [])):,}"
    )
    if indexes.get("non_author"):
        na = indexes["non_author"]
        print(f"  non_author sample: first={na[:15]} last={na[-10:]}")

    # 1. Volume geometry
    print("\n--- 1. VOLUME GEOMETRY ---")
    vol_stats: dict[str, dict] = {}
    empty_pages = []
    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        v = str(pg.get("vol"))
        p = pg.get("page")
        txt = pg.get("text") or ""
        if not txt.strip():
            empty_pages.append(idx1)
        st = vol_stats.setdefault(
            v, {"count": 0, "first_idx": idx1, "last_idx": idx1, "first_pg": p, "last_pg": p}
        )
        st["count"] += 1
        st["last_idx"] = idx1
        st["last_pg"] = p
    for v, st in vol_stats.items():
        print(
            f"  vol={v:>4} | pages={st['count']:>4} | idx={st['first_idx']:>4}..{st['last_idx']:>4} | "
            f"printed={st['first_pg']}..{st['last_pg']}"
        )
    print(f"Empty pages: {len(empty_pages)} -> {empty_pages[:20]}")

    # Inspect first 12 pages and first 2 pages of each volume to detect intros/covers
    print("\n--- 1B. FIRST 10 PAGES PREVIEW ---")
    for idx0 in range(min(10, len(pages))):
        pg = pages[idx0]
        t = (pg.get("text") or "").replace("\n", " // ")
        print(f"  p{idx0+1:4d} (v{pg.get('vol')}/pg{pg.get('page')}): {t[:180]}")

    print("\n--- 1C. VOLUME BOUNDARY PAGES ---")
    for v, st in list(vol_stats.items())[1:]:
        fi = st["first_idx"]
        pg = pages[fi - 1]
        t = (pg.get("text") or "").replace("\n", " // ")
        print(f"  vol {v} start p{fi:4d} (pg{pg.get('page')}): {t[:180]}")

    # 2. Markup, tags, entities, footnotes, ligatures
    print("\n--- 2. MARKUP, TAGS, ENTITIES, FOOTNOTES, LIGATURES ---")
    tag_counter: Counter[str] = Counter()
    entity_counter: Counter[str] = Counter()
    lig_counter: Counter[str] = Counter()
    fn_sep_pages: list[int] = []
    hr_pages: list[int] = []
    star_note_lines = 0
    star_note_samples: list[tuple[int, str]] = []
    inline_page_markers = 0
    dots_only_body = 0
    title_span_outside_text: list[tuple[int, str]] = []

    tag_re = re.compile(r"</?([a-zA-Z0-9_-]+)[^>]*>")
    ent_re = re.compile(r"&[a-zA-Z0-9#]+;")
    fn_sep_re = re.compile(r"\n?\s*_{5,}\s*\n?")
    title_span_re = re.compile(r'<span\s+data-type="title"[^>]*>.*?</span>', re.DOTALL | re.IGNORECASE)

    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        txt = pg.get("text") or ""
        for m in tag_re.finditer(txt):
            tag_counter[m.group(0)[:45] if m.group(1).lower() == "span" else m.group(1).lower()] += 1
        for m in ent_re.finditer(txt):
            entity_counter[m.group(0)] += 1
        for ch in txt:
            if ch in LIGATURE_MAP:
                lig_counter[ch] += 1
        inline_page_markers += len(re.findall(r"⦗[^⦘]*⦘", txt))
        if fn_sep_re.search(txt):
            fn_sep_pages.append(idx1)
            body_part = fn_sep_re.split(txt, maxsplit=1)[0].strip()
            if body_part and re.match(r"^[\s.…ـ\-]+$", body_part):
                dots_only_body += 1
        if re.search(r"<hr\b", txt, re.IGNORECASE):
            hr_pages.append(idx1)
        for ln in txt.splitlines():
            if "(*)" in ln or "( * )" in ln or re.search(r"\(\*+\)", ln):
                star_note_lines += 1
                if len(star_note_samples) < 8:
                    star_note_samples.append((idx1, ln[:180]))

    # Aggregate tags cleanly by tag name + attribute pattern
    span_attrs: Counter[str] = Counter()
    raw_tag_names: Counter[str] = Counter()
    for pg in pages:
        txt = pg.get("text") or ""
        for m in tag_re.finditer(txt):
            raw_tag_names[m.group(1).lower()] += 1
            if m.group(1).lower() == "span" and not m.group(0).startswith("</"):
                attr_norm = re.sub(r"toc-\d+", "toc-N", m.group(0))
                attr_norm = re.sub(r"link-\d+", "link-N", attr_norm)
                span_attrs[attr_norm] += 1

    print(f"HTML tag names: {raw_tag_names.most_common(20)}")
    print(f"Span open patterns: {span_attrs.most_common(15)}")
    print(f"HTML entities: {entity_counter.most_common(15)}")
    print(f"Inline page markers ⦗...⦘: {inline_page_markers:,}")
    print(f"Footnote sep (_____) pages: {len(fn_sep_pages)} | dots_only_body: {dots_only_body} | sample: {fn_sep_pages[:15]}")
    print(f"<hr> pages: {len(hr_pages)} -> {hr_pages[:15]}")
    print(f"(*) star-note lines: {star_note_lines:,}")
    for p, s in star_note_samples:
        print(f"  (*) p{p}: {s}")
    print(f"Unicode ligatures total={sum(lig_counter.values()):,}: {[(repr(k), LIGATURE_MAP[k].strip(), v) for k, v in lig_counter.most_common(15)]}")

    # 3. Heading hierarchy
    print("\n--- 3. HEADINGS HIERARCHY ---")
    headings = indexes.get("headings", [])
    lvl_counts = Counter(h.get("level") for h in headings)
    print(f"Heading level counts: {dict(sorted(lvl_counts.items()))}")
    lvl1 = [h for h in headings if h.get("level") == 1]
    print(f"Level-1 headings ({len(lvl1)}):")
    for h in lvl1[:45]:
        print(f"  p{h['page']:4d} | {h['title']}")
    if len(lvl1) > 45:
        print(f"  ... ({len(lvl1) - 45} more level-1 headings) ... last 5:")
        for h in lvl1[-5:]:
            print(f"  p{h['page']:4d} | {h['title']}")

    # 4. Numbering formats & gaps
    print("\n--- 4. NUMBERING ANALYSIS ---")
    line_num_re = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*([-–—\.]|م\s*-|مكرر\s*-)\s*(.*)$")
    bracket_num_re = re.compile(r"^\s*[\(\[]\s*([٠-٩0-9]{1,5})\s*[\)\]]\s*[-–—]?\s*(.*)$")
    title_inline_num_re = re.compile(r"^\s*<span[^>]*>\s*([٠-٩0-9]{1,5})\s*[-–—]")

    std_nums: list[tuple[int, int, str, str]] = []  # (idx1, num_int, sep, rest)
    sep_counter: Counter[str] = Counter()
    bracket_nums = 0
    title_inline_nums = 0
    chapter_like_numbered = 0
    pages_with_nums: set[int] = set()
    nums_per_page: Counter[int] = Counter()

    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        txt = html.unescape(pg.get("text") or "")
        body = fn_sep_re.split(txt, maxsplit=1)[0]
        body_no_title = title_span_re.sub("", body)
        for ln in body.splitlines():
            s = ln.strip()
            if not s:
                continue
            if title_inline_num_re.match(s):
                title_inline_nums += 1
        for ln in body_no_title.splitlines():
            s = ln.strip()
            if not s:
                continue
            m = line_num_re.match(s)
            if m:
                n_int = p_int(m.group(1))
                sep = m.group(2).strip()
                rest = m.group(3).strip()
                rest_norm = normalize_ar(rest[:40])
                if re.match(r"^(?:باب|كتاب|ابواب|فصل|تتمه)\b", rest_norm):
                    chapter_like_numbered += 1
                    continue
                sep_counter[sep] += 1
                std_nums.append((idx1, n_int, sep, rest))
                pages_with_nums.add(idx1)
                nums_per_page[idx1] += 1
            elif bracket_num_re.match(s):
                bracket_nums += 1

    print(f"Standard numbered lines (excl chapter-like): {len(std_nums):,} | chapter-like skipped: {chapter_like_numbered}")
    print(f"Separator breakdown: {sep_counter.most_common()}")
    print(f"Bracketed-number lines: {bracket_nums} | <span title> starting with number: {title_inline_nums}")
    if std_nums:
        all_n = [x[1] for x in std_nums]
        c_n = Counter(all_n)
        min_n, max_n = min(all_n), max(all_n)
        expected_set = set(range(1, max_n + 1))
        missing = sorted(expected_set - set(all_n))
        dups = sorted([(k, v) for k, v in c_n.items() if v > 1])
        # Check non-monotonic jumps
        jumps = []
        for i in range(1, len(std_nums)):
            prev_n = std_nums[i - 1][1]
            cur_n = std_nums[i][1]
            if cur_n != prev_n + 1:
                jumps.append((std_nums[i][0], prev_n, cur_n))
        print(f"Min num={min_n}, Max num={max_n}, Unique={len(c_n):,}")
        print(f"Missing in 1..{max_n}: {len(missing)} -> first 30: {missing[:30]}")
        print(f"Duplicate numbers: {len(dups)} -> first 30: {dups[:30]}")
        print(f"Non-+1 transitions: {len(jumps)} -> first 25: {jumps[:25]}")
        dist_per_page = Counter(nums_per_page.values())
        print(f"Hadiths per numbered page distribution: {dict(sorted(dist_per_page.items()))}")

    # Check pages with NO numbers (and not pure title pages)
    unnum_non_title = []
    pure_title_pages = 0
    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        if idx1 in pages_with_nums:
            continue
        txt = html.unescape(pg.get("text") or "")
        body = fn_sep_re.split(txt, maxsplit=1)[0].strip()
        rem = title_span_re.sub("", body).strip()
        if not rem:
            pure_title_pages += 1
        else:
            unnum_non_title.append((idx1, len(rem), rem.replace("\n", " // ")[:120]))
    print(f"Pure title pages (no numbers): {pure_title_pages} | Unnumbered non-title pages: {len(unnum_non_title)}")
    for p, ln_len, sn in unnum_non_title[:15]:
        print(f"  unnum p{p:4d} (len={ln_len:4d}): {sn}")

    # 5. Opening patterns & trailing 'رواه ...' patterns across numbered entries
    print("\n--- 5. OPENING PATTERNS & RAWAAHU (رواه) CLAUSES ---")
    open_cats: Counter[str] = Counter()
    open_other_samples: list[tuple[int, int, str]] = []
    rawahu_count = 0
    no_rawahu_samples: list[tuple[int, int, str]] = []
    ahmad_only_rough = 0
    source_combos: Counter[str] = Counter()

    # Build quick raw blocks by splitting numbered lines across pages
    blocks: list[dict] = []
    cur: dict | None = None
    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        txt = html.unescape(pg.get("text") or "")
        body, fn = (fn_sep_re.split(txt, maxsplit=1) + [""])[:2]
        # Remove title spans while keeping track if a title appears
        for ln in body.splitlines():
            s = ln.strip()
            if not s:
                continue
            if title_span_re.fullmatch(s):
                continue
            s_clean_t = title_span_re.sub("", s).strip()
            if not s_clean_t:
                continue
            m = line_num_re.match(s_clean_t)
            if m and not re.match(r"^(?:باب|كتاب|ابواب|فصل|تتمه)\b", normalize_ar(m.group(3)[:40])):
                cur = {
                    "idx1": idx1,
                    "num": p_int(m.group(1)),
                    "lines": [m.group(3).strip()],
                    "fn": [fn.strip()] if fn.strip() else [],
                }
                blocks.append(cur)
            else:
                if cur is not None:
                    cur["lines"].append(s_clean_t)
                    if fn.strip() and fn.strip() not in cur["fn"]:
                        cur["fn"].append(fn.strip())

    rawahu_re = re.compile(r"(?:^|[\n\.\،\؛:\s])(و?رواه\s+[^\n]+|و?رواهما\s+[^\n]+|و?رواها\s+[^\n]+|و?روى\s+[^\n]+)", re.MULTILINE)
    for b in blocks:
        full = "\n".join(b["lines"])
        cl = clean_raw_markup(full, preserve_newlines=True)
        nm_head = normalize_ar(cl[:90])
        if re.match(r"^وعن(?:ه|ها|هما|هم)\b", nm_head):
            open_cats["وعنه/وعنها/وعنهما/وعنهم"] += 1
        elif re.match(r"^و?عن\s+", nm_head):
            open_cats["عن <صحابي>"] += 1
        elif re.match(r"^(?:حدثن|اخبرن|انبان)", nm_head):
            open_cats["classical_isnad"] += 1
        elif re.match(r"^و?(?:قال|قالت)\s+", nm_head):
            open_cats["قال/قالت ..."] += 1
        elif re.match(r"^و?(?:ان|انه|انها)\s+", nm_head):
            open_cats["أن/أنه ..."] += 1
        else:
            open_cats["other"] += 1
            if len(open_other_samples) < 15:
                open_other_samples.append((b["idx1"], b["num"], cl[:110]))

        # Check trailing رواه
        unvoc = strip_diacritics(cl).translate(ARABIC_CHAR_MAP)
        # Look for last رواه / رواهما / رواه ...
        rm = list(re.finditer(r"(?:^|[\s\.،؛:»\"\)])و?(?:رواه|رواهما|رواها|روي\s+(?:احمد|ابو|الطبراني|البزار))\b", unvoc))
        if rm:
            rawahu_count += 1
            tail = unvoc[rm[-1].start() :].strip()
            # Rough first sentence up to period/comma/في/وإسناده/ورجاله
            src_clause = re.split(r"[\.،؛\n]|(?:ورجاله|واسنا|واسناده|وفيه|وهو|الا\s+ان|باختصار|باسناد)", tail, maxsplit=1)[0].strip()
            src_norm = normalize_ar(src_clause)[:60]
            source_combos[src_norm] += 1
            # Rough ahmad-only check
            has_ahmad = "احمد" in src_norm or "عبد الله" in src_norm
            has_other = any(
                k in src_norm
                for k in ("طبراني", "بزار", "يعلي", "كبير", "اوسط", "صغير", "اخر", "شاميين", "مسند الشاميين", "عبد الله")
            )
            if "احمد" in src_norm and not any(k in src_norm for k in ("طبراني", "بزار", "يعلي", "كبير", "اوسط", "صغير")):
                ahmad_only_rough += 1
        else:
            if len(no_rawahu_samples) < 20:
                no_rawahu_samples.append((b["idx1"], b["num"], cl.replace("\n", " // ")[:150]))

    print(f"Total blocks assembled: {len(blocks):,}")
    print(f"Opening categories: {open_cats.most_common()}")
    print("Opening 'other' samples:")
    for p, n, s in open_other_samples:
        print(f"  p{p} #{n}: {s}")
    print(f"\nBlocks with رواه/روى: {rawahu_count:,}/{len(blocks):,} ({rawahu_count/max(1,len(blocks)):.2%})")
    print(f"Blocks WITHOUT رواه: {len(blocks) - rawahu_count:,}")
    for p, n, s in no_rawahu_samples[:15]:
        print(f"  NO-RAWAHU p{p} #{n}: {s}")
    print(f"\nTop 30 source clauses after رواه:")
    for sc, cnt in source_combos.most_common(30):
        print(f"  {cnt:5d} | {sc}")
    print(f"Rough Ahmad-only count (no Tabarani/Bazzar/Abu Ya'la): {ahmad_only_rough:,}")

    # 6. Footnotes inspection
    print("\n--- 6. FOOTNOTES (78 pages) PREVIEW ---")
    for p in fn_sep_pages[:12]:
        txt = html.unescape(pages[p - 1].get("text") or "")
        _, fn = fn_sep_re.split(txt, maxsplit=1)
        print(f"  FN p{p}: {fn.strip().replace(chr(10), ' // ')[:180]}")

    elapsed = time.perf_counter() - t0
    print(f"\nElapsed: {elapsed:.2f}s")


if __name__ == "__main__":
    main()
