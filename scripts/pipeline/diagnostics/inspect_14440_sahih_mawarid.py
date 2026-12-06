"""Forensic in-memory structural inspection for Sahih Mawarid al-Zam'an (14440 — Al-Albani).

Zero-token inspection script: reads data/raw/14440.json and data/raw/14440.meta.json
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

RAW_PATH = ROOT / "data" / "raw" / "14440.json"
META_PATH = ROOT / "data" / "raw" / "14440.meta.json"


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
    print("first 20 headings:")
    for h in headings[:20]:
        print("  ", (h.get("page"), h.get("level"), h.get("title", "")[:70]))
    print("last 15 headings:")
    for h in headings[-15:]:
        print("  ", (h.get("page"), h.get("level"), h.get("title", "")[:70]))

    # Volume table
    vols: dict[str, list[tuple[int, object]]] = defaultdict(list)
    for idx0, pg in enumerate(pages):
        vols[str(pg.get("vol"))].append((idx0 + 1, pg.get("page")))
    print("\nVolume breakdown:")
    for v, lst in vols.items():
        print(f"  vol={v!r:10s} | count={len(lst):5d} | idx1={lst[0][0]}..{lst[-1][0]} | pg={lst[0][1]}..{lst[-1][1]}")

    print("\nFirst 15 pages preview:")
    for idx0 in range(min(15, len(pages))):
        pg = pages[idx0]
        txt = (pg.get("text") or "").replace("\n", " // ")
        print(f"  p{idx0+1} (vol={pg.get('vol')}, pg={pg.get('page')}): {txt[:150]}")

    print("\nVolume transitions (first 5 & last 5 pages of each vol):")
    for v, lst in vols.items():
        for idx1, pno in lst[:5] + lst[-5:]:
            txt = (pages[idx1 - 1].get("text") or "").replace("\n", " // ")
            print(f"  vol={v} p{idx1} (pg={pno}): {txt[:140]}")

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
    bracket_fn_count = 0

    fn_opener_counts: Counter[str] = Counter()
    fn_eq_cont = 0
    fn_sep_re = re.compile(r"\n?\s*_{5,}\s*\n?")

    for idx0, pg in enumerate(pages):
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
        if fn_sep_re.search(t):
            fn_sep_pages += 1
            parts = fn_sep_re.split(t, maxsplit=1)
            fn_part = parts[1].strip() if len(parts) > 1 else ""
            if fn_part:
                first_ln = fn_part.splitlines()[0].strip()
                if first_ln.startswith("="):
                    fn_eq_cont += 1
                m_op = re.match(r"^(\(\^?[٠-٩0-9]+\)|\[[٠-٩0-9]+\]|[٠-٩0-9]+[-–—\.\)]|=|\(\*\)|\*)", first_ln)
                fn_opener_counts[m_op.group(1) if m_op else first_ln[:25]] += 1
        if "<hr" in t.lower():
            hr_pages += 1
        page_marker_count += len(re.findall(r"⦗[^⦘]*⦘", t))
        if re.search(r"^\s*(?:\.\s*){4,}\s*$", t, re.M):
            dots_pages += 1
        quran_open += t.count("﴿")
        quran_close += t.count("﴾")
        caret_fn_count += len(re.findall(r"\(\^[٠-٩0-9]+\)", t))
        paren_fn_count += len(re.findall(r"\([٠-٩0-9]{1,2}\)", t))
        bracket_fn_count += len(re.findall(r"\[[٠-٩0-9]{1,2}\]", t))

    print("Top HTML tags:", tag_counts.most_common(20))
    print("Top <span> attrs:", span_attrs.most_common(15))
    print("HTML entities:", entity_counts.most_common(15))
    print("Islamic ligatures:", lig_counts.most_common(20))
    print(
        f"fn_sep_pages={fn_sep_pages} (eq_cont={fn_eq_cont}) | hr_pages={hr_pages} | "
        f"page_markers={page_marker_count} | dots_pages={dots_pages} | "
        f"quran=({quran_open},{quran_close}) | (^N)={caret_fn_count} | (N)={paren_fn_count} | [N]={bracket_fn_count}"
    )
    print("Top footnote openers:", fn_opener_counts.most_common(20))

    print("\n" + "=" * 72)
    print("3. HADITH NUMBERING AUDIT (DUAL & SINGLE NUMBERING)")
    print("=" * 72)
    # Inspect all numbered body lines (excluding footnotes)
    dual_re = re.compile(
        r"^\s*(?:<[^>]+>\s*)*([٠-٩0-9]{1,5})\s*[-–—]\s*[\(\[]?([٠-٩0-9]{1,5})[\)\]]?\s*[-–—]?\s*(.*)$"
    )
    single_re = re.compile(r"^\s*(?:<[^>]+>\s*)*([٠-٩0-9]{1,5})\s*([-–—\.\)])\s*(.*)$")
    paren_dual_re = re.compile(
        r"^\s*(?:<[^>]+>\s*)*[\(\[]([٠-٩0-9]{1,5})[\)\]]\s*[-–—]?\s*(.*)$"
    )

    dual_hits: list[tuple[int, int, int, str]] = []
    single_hits: list[tuple[int, int, str, str]] = []
    other_num_lines: list[tuple[int, str]] = []

    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        t = html.unescape(pg.get("text") or "")
        body = fn_sep_re.split(t, maxsplit=1)[0]
        for ln in body.splitlines():
            s = ln.strip()
            if not s:
                continue
            if s.startswith('<span data-type="title"') and s.endswith("</span>"):
                continue
            s_clean = clean_raw_markup(s, preserve_newlines=False)
            if not s_clean:
                continue
            # Exclude headings like '١ - كتاب ...' or '٢ - باب ...'
            m_d = dual_re.match(s_clean)
            if m_d:
                n1, n2, rest = p_int(m_d.group(1)), p_int(m_d.group(2)), m_d.group(3)
                rest_norm = normalize_ar(rest[:30])
                if not re.match(r"^(?:باب|كتاب|ابواب)\b", rest_norm):
                    dual_hits.append((idx1, n1, n2, rest[:80]))
                    continue
            m_s = single_re.match(s_clean)
            if m_s:
                n1, sep, rest = p_int(m_s.group(1)), m_s.group(2), m_s.group(3)
                rest_norm = normalize_ar(rest[:30])
                if not re.match(r"^(?:باب|كتاب|ابواب)\b", rest_norm):
                    single_hits.append((idx1, n1, sep, rest[:80]))
                    continue
            if re.match(r"^[\(\[]?[٠-٩0-9]", s_clean):
                if len(other_num_lines) < 30:
                    other_num_lines.append((idx1, s_clean[:100]))

    print(f"Dual-numbered lines (N1 - N2 ...): {len(dual_hits)}")
    print(f"Single-numbered lines (N1 sep ...): {len(single_hits)}")
    print("Sample dual hits (first 10 & last 5):")
    for x in dual_hits[:10] + dual_hits[-5:]:
        print("  ", x)
    print("Sample single hits (first 25):")
    for x in single_hits[:25]:
        print("  ", x)
    if other_num_lines:
        print("Other digit-starting lines (first 25):")
        for x in other_num_lines[:25]:
            print("  ", x)

    # Check sequence of primary number across dual + single dash hits
    all_dash = [(p, n1, f"dual:{n2}", r) for p, n1, n2, r in dual_hits] + [
        (p, n1, f"single:{sep}", r) for p, n1, sep, r in single_hits if sep in ("-", "–", "—")
    ]
    all_dash.sort(key=lambda x: (x[0], x[1]))
    if all_dash:
        vals = [x[1] for x in all_dash]
        uniq = set(vals)
        max_n = int(indexes.get("number_max") or max(vals))
        missing = sorted(set(range(1, max_n + 1)) - uniq)
        extra = sorted(uniq - set(range(1, max_n + 1)))
        dups = sorted(k for k, v in Counter(vals).items() if v > 1)
        print(f"\nCombined dash-numbered total: {len(all_dash)} | unique={len(uniq)} | min={min(vals)}, max={max(vals)} | meta.number_max={indexes.get('number_max')}")
        print(f"Missing from 1..{max_n} ({len(missing)}): {missing[:60]}")
        print(f"Extra > {max_n} ({len(extra)}): {extra[:30]}")
        print(f"Duplicates ({len(dups)}): {dups[:40]}")

    print("\n" + "=" * 72)
    print("4. AL-ALBANI VERDICT LINES & (قلت) REMARKS")
    print("=" * 72)
    verdict_line_re = re.compile(
        r"^\s*(?:<[^>]+>\s*)*"
        r"((?:صحيح|حسن|ضعيف|موضوع|باطل|منكر|شاذ|إسناده|حديث|أثر|موقوف|مقطوع|مرسل)[^\n]{0,120})$"
    )
    verdict_openings: Counter[str] = Counter()
    verdict_samples: dict[str, str] = {}
    qultu_counts: Counter[str] = Counter()
    qultu_samples: list[tuple[int, str]] = []
    verdict_total = 0

    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        t = html.unescape(pg.get("text") or "")
        body = fn_sep_re.split(t, maxsplit=1)[0]
        for ln in body.splitlines():
            s = clean_raw_markup(ln, preserve_newlines=False)
            if not s:
                continue
            sn = normalize_ar(s)
            if re.match(r"^(?:\(\s*قلت\s*\)|قلت\s*[:،]|قال\s+الالباني|قال\s+الشيخ)", sn):
                key = sn[:20]
                qultu_counts[key] += 1
                if len(qultu_samples) < 20:
                    qultu_samples.append((idx1, s[:120]))
            # Check standalone verdict line (often starts with صحيح / حسن / etc. followed by - or /)
            if re.match(r"^(?:صحيح|حسن|ضعيف|موضوع|اسناده|موقوف|مقطوع|مرسل|لا\s+اصل|منكر|شاذ)\b", sn):
                # Check if looks like verdict rather than matn
                if re.search(r"[-–—/]|لغيره|الاسناد|موقوف|مقطوع|صحيحه|التعليق|الروض|الارواء|صحيح\s+ابي|صحيح\s+الترمذي|المشكاه|الترغيب|الجامع|الضعيفه|غريب|جيد", sn) or len(sn.split()) <= 5:
                    verdict_total += 1
                    first_tok = " ".join(sn.split()[:4])
                    verdict_openings[first_tok] += 1
                    if first_tok not in verdict_samples:
                        verdict_samples[first_tok] = f"(p{idx1}) {s[:110]}"

    print(f"Detected verdict-like lines: {verdict_total}")
    print("Top 40 verdict line openings:")
    for k, cnt in verdict_openings.most_common(40):
        print(f"  {cnt:4d} | {k:38s} | ex: {verdict_samples[k][:85]}")

    print(f"\n(قلت)/قلت lines total: {sum(qultu_counts.values())}")
    print("Top qultu openers:", qultu_counts.most_common(10))
    for p, snip in qultu_samples[:12]:
        print(f"  p{p}: {snip}")

    print("\n" + "=" * 72)
    print("5. NARRATION STRUCTURE (ISNAD vs NO-ISNAD, MAWQUF/MAQTU, FOOTNOTE CONTENT)")
    print("=" * 72)
    starts_an = 0
    starts_isnad = 0
    has_qala_ibn_hibban = 0
    has_tahwil = 0
    fn_has_grade = 0
    fn_samples: list[tuple[int, str]] = []
    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        t = html.unescape(pg.get("text") or "")
        parts = fn_sep_re.split(t, maxsplit=1)
        body = clean_raw_markup(parts[0], preserve_newlines=True)
        fn = clean_raw_markup(parts[1], preserve_newlines=False) if len(parts) > 1 else ""
        bn = normalize_ar(body)
        if "قال ابن حبان" in bn or "قال ابو حاتم" in bn:
            has_qala_ibn_hibban += 1
        if re.search(r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)[\s،.:؛\-]+(?:و?(?:حدثن|اخبرن|انبان|قال))", strip_diacritics(body).translate(ARABIC_CHAR_MAP)):
            has_tahwil += 1
        if fn:
            fnn = normalize_ar(fn)
            if re.search(r"\b(?:صحيح|حسن|ضعيف|موضوع|موقوف|مقطوع|مرسل|منقطع|شاذ)\b", fnn):
                fn_has_grade += 1
            if len(fn_samples) < 15 and idx1 > 20:
                fn_samples.append((idx1, fn[:140]))

    for _, _, _, rest in dual_hits:
        rn = normalize_ar(rest)
        if re.match(r"^(?:عن|ان|سمعت|رايت)\b", rn):
            starts_an += 1
        elif re.match(r"^(?:حدثن[اي]|اخبرن[اي]|انبان[اي])\b", rn):
            starts_isnad += 1

    print(f"Dual-numbered starts with عن/أن: {starts_an} | starts with حدثنا/أخبرنا: {starts_isnad}")
    print(f"Pages mentioning 'قال ابن حبان'/'قال أبو حاتم': {has_qala_ibn_hibban}")
    print(f"Pages with Tahwil 'ح': {has_tahwil}")
    print(f"Footnotes containing grade words: {fn_has_grade} / {fn_sep_pages}")
    print("Sample footnotes (p > 20):")
    for p, snip in fn_samples:
        print(f"  p{p}: {snip}")

    print(f"\nCompleted in {time.perf_counter() - t0:.2f}s")


if __name__ == "__main__":
    main()
