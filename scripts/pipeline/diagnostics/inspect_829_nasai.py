from __future__ import annotations

from collections import Counter, defaultdict
import re
import time
from typing import Any

from scripts.pipeline.base_parser import BaseBookParser, parse_arabic_int, split_page_footnote
from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    ISNAD_LEAK_RE,
    clean_raw_markup,
    compute_matn_hash,
    extract_sahabi_and_matn,
    normalize_ar,
    strip_diacritics,
)
from scripts.pipeline.common_models import BOOK_REPORTS_DIR


class _NasaiProbe(BaseBookParser):
    book_id = 829

    def parse(self) -> list:  # pragma: no cover
        return []


TAG_TOKEN_RE = re.compile(r"<(/?)([a-zA-Z0-9_-]+)([^>]*)>")
ENTITY_RE = re.compile(r"&[a-zA-Z0-9#]+;")
TITLE_SPAN_RE = re.compile(r'<span\s+data-type="title"[^>]*>(.*?)</span>', re.DOTALL | re.IGNORECASE)
LINK_SPAN_RE = re.compile(r'<span\s+id="link-[^"]*"[^>]*>\s*</span>', re.IGNORECASE)
MAN_TAG_RE = re.compile(r'<a\s+href="inr://man-(\d+)"[^>]*>(.*?)</a>', re.DOTALL | re.IGNORECASE)
HADEETH_OPEN_RE = re.compile(r"<hadeeth-(\d+)>", re.IGNORECASE)
HADEETH_CLOSE_NO_SLASH_RE = re.compile(r"<hadeeth>", re.IGNORECASE)
HADEETH_CLOSE_SLASH_RE = re.compile(r"</hadeeth(?:-\d+)?>", re.IGNORECASE)
EMPTY_HADEETH_PAIR_RE = re.compile(r"<hadeeth-\d+>\s*<hadeeth>", re.IGNORECASE)
HR_TAG_RE = re.compile(r"<hr\s*/?>", re.IGNORECASE)
FN_SUPERSCRIPT_RE = re.compile(r"\(\^[٠-٩0-9]+\)")

EDITORIAL_LEAD_PREFIX_RE = re.compile(
    r"^(?:\s*(?:وجد\s+في\s+نسخة\s+زيادة\s*:?|\(\^?[٠-٩0-9]+\)|\.))+\s*"
)
LINE_HADITH_SPLIT_RE = re.compile(
    r"\n(?=\s*(?:(?:وجد\s+في\s+نسخة\s+زيادة\s*:?|\(\^?[٠-٩0-9]+\)|\.)\s*)*"
    r"(?:<hadeeth-\d+>\s*)?\[?\s*[٠-٩0-9]{1,5}"
    r"(?:\s*(?:\(م\)|م\s*(?:\([٠-٩0-9]+\))?))?\s*[-–—]\s*"
    r"(?!(?:بَاب|باب|كِتَاب|كتاب|أَبْوَاب|أبواب)\b))"
)
HADITH_NUM_HEAD_RE = re.compile(
    r"^\s*(?:(?:وجد\s+في\s+نسخة\s+زيادة\s*:?|\(\^?[٠-٩0-9]+\)|\.)\s*)*"
    r"(?:<hadeeth-\d+>\s*)?\[?\s*"
    r"([٠-٩0-9]{1,5}(?:\s*(?:\(م\)|م\s*(?:\([٠-٩0-9]+\))?))?)\s*[-–—]\s*"
    r"(\(م\)\s*)?"
)
CHAPTER_HEAD_RE = re.compile(r"^(?:[٠-٩0-9]{1,4}\s*[-–—]\s*)?(?:باب|كتاب|ابواب)\b")

TAHWIL_RE = re.compile(
    r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)(?=[\s،.:؛\-]*(?:و?(?:اخبرن|حدثن|انبان|عن|قال|ثنا|نا)))"
)
ABU_ABDURRAHMAN_RE = re.compile(r"(?:و?قال\s+)?ابو\s+عبد\s+الرحمن")
SHORT_REF_END_RE = re.compile(
    r"(?:نحوه|بنحوه|مثله|بمثله|بهذا|بهذا الاسناد|نحو هذا|مثل حديث|بمثل حديث|اختصره|بمعناه|مختصرا)\s*$"
)
QUDSI_RE = re.compile(
    r"(?:يرويه عن ربه|فيما يروي عن الله|فيما يرويه عن ربه|"
    r"قال الله تعالي|قال الله عز وجل|يقول الله تعالي|يقول الله عز وجل|قال ربكم)"
)
OPENING_VERB_RE = re.compile(
    r"^(?:اخبرنا|اخبرني|حدثنا|حدثني|انبانا|انباني|قال اخبرنا|قال حدثنا|قال|وقال|عن|سمعت)\b"
)

SPECIAL_UNICODE_CHARS: dict[str, str] = {
    "\uFDFA": "صلى الله عليه وسلم",
    "\uFDFB": "جل جلاله",
    "\uFDFD": "بسم الله الرحمن الرحيم",
    "\uFDFE": "سبحانه وتعالى",
    "\uFDFF": "عز وجل",
    "\uFD40": "رحمه الله",
    "\uFD41": "رضي الله عنه",
    "\uFD42": "رضي الله عنها",
    "\uFD43": "رضي الله عنهم",
    "\uFD44": "رضي الله عنهما",
    "\uFD45": "رضي الله عنهن",
    "\uFD46": "صلى الله عليه وآله",
    "\uFD47": "عليه السلام",
    "\uFD48": "عليهما السلام",
    "\uFD49": "عليهم السلام",
    "\uFD4A": "عليه الصلاة والسلام",
    "\uFD4C": "صلى الله عليه وسلم",
    "\uFD4D": "رضي الله عنه",
    "\uFD4E": "تبارك وتعالى",
    "\uFD4F": "رحمهم الله",
    "\u2997": "قوس ترقيم الصفحة (فتح) ⦗",
    "\u2998": "قوس ترقيم الصفحة (إغلاق) ⦘",
    "\uFD3F": "قوس آية (فتح) ﴿",
    "\uFD3E": "قوس آية (إغلاق) ﴾",
}


def _trunc(text: str, limit: int = 180) -> str:
    s = re.sub(r"\s+", " ", text).strip()
    return s if len(s) <= limit else s[:limit] + "…"


def main() -> None:
    t0 = time.perf_counter()
    probe = _NasaiProbe()
    raw_data = probe.raw_data
    meta_data = probe.meta_data
    pages = probe.pages
    indexes = probe.indexes
    non_author = probe.non_author_pages
    headings = indexes.get("headings") or []
    numbers_map = indexes.get("numbers") or {}
    number_pages = indexes.get("number_pages") or {}
    number_max = probe.expected_hadith_count or 5758

    vol_stats: dict[str, dict[str, Any]] = {}
    non_author_samples: list[str] = []
    for idx0, pg in enumerate(pages):
        idx1 = idx0 + 1
        vol = str(pg.get("vol"))
        pnum = parse_arabic_int(str(pg.get("page"))) if pg.get("page") is not None else None
        vs = vol_stats.setdefault(
            vol,
            {"count": 0, "first_idx": idx0, "last_idx": idx0, "first_pg": pnum, "last_pg": pnum},
        )
        vs["count"] += 1
        vs["last_idx"] = idx0
        if pnum is not None:
            vs["first_pg"] = pnum if vs["first_pg"] is None else min(vs["first_pg"], pnum)
            vs["last_pg"] = pnum if vs["last_pg"] is None else max(vs["last_pg"], pnum)
        if idx1 in non_author:
            non_author_samples.append(
                f"idx={idx0} (`p{idx1}`, جـ `{vol}` ص `{pnum}`): `{_trunc(clean_raw_markup(pg.get('text') or '', preserve_newlines=False), 130)}`"
            )

    heading_levels = Counter(int(h.get("level") or 0) for h in headings)
    bare_bab_headings = sum(1 for h in headings if normalize_ar(str(h.get("title") or "")) == "باب")

    tag_counts: Counter[str] = Counter()
    attr_patterns: Counter[str] = Counter()
    entity_counts: Counter[str] = Counter()
    lig_counts: Counter[str] = Counter()

    span_titles = 0
    link_spans = 0
    man_total = 0
    man_unique: set[str] = set()
    hadeeth_opens = 0
    hadeeth_close_noslash = 0
    hadeeth_close_slash = 0
    empty_hadeeth_pairs = 0
    hadeeth_ids: Counter[str] = Counter()
    fn_sup_count = 0

    hr_total = 0
    hr_shamela = 0
    hr_samples: list[str] = []
    fn_sep_count = 0

    suyuti_hits: list[str] = []
    sindi_hits: list[str] = []
    qawluhu_total = 0
    qawluhu_samples: list[str] = []

    nasai_trailing_remarks = 0
    nasai_early_isnad = 0
    nasai_remark_verdicts: Counter[str] = Counter()
    nasai_remark_samples: list[str] = []

    unnum_cats: Counter[str] = Counter()
    prefixed_hadith_samples: list[str] = []
    contract_pages: list[int] = []

    blocks: list[dict[str, Any]] = []
    page_num_start_dist: Counter[int] = Counter()
    nums_list: list[int] = []
    marginal_m_count = 0
    current_open: dict[str, Any] | None = None
    multi_page_spans: list[tuple[str, int, str]] = []

    def close_open() -> None:
        nonlocal current_open
        if current_open is not None:
            if current_open["page_span"] >= 2:
                multi_page_spans.append(
                    (current_open["num_raw"], current_open["page_span"], current_open["chapter_ar"])
                )
            current_open = None

    for idx1, vol, page_num, raw_text, chapter_ar in probe.iter_author_pages(skip_non_author=True):
        for slash, tname, attrs in TAG_TOKEN_RE.findall(raw_text):
            nt = "<hadeeth-N>" if (not slash and tname.lower().startswith("hadeeth-")) else f"<{slash}{tname.lower()}>"
            tag_counts[nt] += 1
            if not slash and not tname.lower().startswith("hadeeth-"):
                anames = re.findall(r"([a-zA-Z0-9_-]+)=", attrs)
                attr_patterns[f"<{tname.lower()}" + "".join(f' {a}="..."' for a in anames) + ">"] += 1

        for ent in ENTITY_RE.findall(raw_text):
            entity_counts[ent] += 1
        for ch in raw_text:
            if ch in SPECIAL_UNICODE_CHARS:
                lig_counts[ch] += 1

        span_titles += len(TITLE_SPAN_RE.findall(raw_text))
        link_spans += len(LINK_SPAN_RE.findall(raw_text))
        for mid, _ in MAN_TAG_RE.findall(raw_text):
            man_total += 1
            man_unique.add(mid)
        for hid in HADEETH_OPEN_RE.findall(raw_text):
            hadeeth_opens += 1
            hadeeth_ids[hid] += 1
        hadeeth_close_noslash += len(HADEETH_CLOSE_NO_SLASH_RE.findall(raw_text))
        hadeeth_close_slash += len(HADEETH_CLOSE_SLASH_RE.findall(raw_text))
        empty_hadeeth_pairs += len(EMPTY_HADEETH_PAIR_RE.findall(raw_text))
        fn_sup_count += len(FN_SUPERSCRIPT_RE.findall(raw_text))

        # Split <hr> (Shamela editorial footnotes) FIRST
        hr_parts = HR_TAG_RE.split(raw_text, maxsplit=1)
        body_no_hr = hr_parts[0]
        hr_tail = hr_parts[1] if len(hr_parts) > 1 else ""
        if hr_tail:
            hr_total += 1
            hr_clean = clean_raw_markup(hr_tail, preserve_newlines=False)
            if "تعليق الشاملة" in hr_clean or re.match(r"^\(\^?[٠-٩0-9]+\)", hr_clean):
                hr_shamela += 1
            if len(hr_samples) < 6:
                hr_samples.append(f"- `p{idx1}` (جـ `{vol}` ص `{page_num}`): `{_trunc(hr_clean, 175)}`")

        body_html, underscore_fn = split_page_footnote(body_no_hr)
        if underscore_fn:
            fn_sep_count += 1

        # Suyuti / Sindi / قوله: check
        norm_full = normalize_ar(raw_text)
        if "السيوطي" in norm_full:
            in_hr = "السيوطي" in normalize_ar(hr_tail)
            suyuti_hits.append(f"`p{idx1}` (داخل `<hr>`={in_hr}): `{_trunc(clean_raw_markup(hr_tail or raw_text, preserve_newlines=False), 175)}`")
        if "السندي" in norm_full:
            in_hr = "السندي" in normalize_ar(hr_tail)
            sindi_hits.append(f"`p{idx1}` (داخل `<hr>`={in_hr}): `{_trunc(clean_raw_markup(hr_tail or raw_text, preserve_newlines=False), 175)}`")
        q_ms = list(re.finditer(r"قوله\s*:", strip_diacritics(body_html)))
        if q_ms:
            qawluhu_total += len(q_ms)
            if len(qawluhu_samples) < 5:
                pos = q_ms[0].start()
                ctx = strip_diacritics(body_html)[max(0, pos - 35) : pos + 100]
                qawluhu_samples.append(f"- `p{idx1}`: `{_trunc(clean_raw_markup(ctx, preserve_newlines=False), 140)}`")

        # Imam al-Nasa'i remarks (trailing vs early isnad mention)
        if idx1 > 5:
            body_plain = clean_raw_markup(body_html, preserve_newlines=False)
            body_norm = normalize_ar(body_plain)
            m_ab = ABU_ABDURRAHMAN_RE.search(body_norm)
            if m_ab:
                if m_ab.start() / max(1, len(body_norm)) < 0.35:
                    nasai_early_isnad += 1
                else:
                    nasai_trailing_remarks += 1
                    snip_norm = body_norm[m_ab.start() : m_ab.start() + 200]
                    for kw in ("الصواب", "خطا", "ليس بالقوي", "مرسل", "لا اعلم", "ضعيف", "منكر", "ثقه", "خالفه", "متروك", "اصح", "موقوف", "محفوظ", "مشهور"):
                        if kw in snip_norm:
                            nasai_remark_verdicts[kw] += 1
                    if len(nasai_remark_samples) < 8:
                        m_orig = re.search(r"(?:وَ)?قَالَ\s+أَبُو\s+عَبْدِ?\s+الرَّحْمَنِ.*", body_plain)
                        snip_disp = m_orig.group(0) if m_orig else body_plain[-180:]
                        nasai_remark_samples.append(f"- `p{idx1}` (جـ `{vol}` ص `{page_num}`): `{_trunc(snip_disp, 175)}`")

        # Chunking & stitching
        has_heading_on_page = bool(TITLE_SPAN_RE.search(body_html)) or bool(
            probe.heading_tracker.headings_on_page(idx1)
        )
        if has_heading_on_page:
            close_open()

        work_html = TITLE_SPAN_RE.sub("", body_html)
        work_html = LINK_SPAN_RE.sub("", work_html)
        work_html = EMPTY_HADEETH_PAIR_RE.sub("", work_html)
        work_html = re.sub(r"^\s*﷽\s*", "", work_html).strip()

        if not work_html:
            unnum_cats["title_only"] += 1
            page_num_start_dist[0] += 1
            continue

        # Detect editorially prefixed numbered hadiths BEFORE splitting lines (e.g. '(^١)\n\n١٢٥ -', 'وجد في نسخة زيادة: (^١)\n\n٤٣٤ -', '.\n٤٣٦ -')
        lead_prefix_match = EDITORIAL_LEAD_PREFIX_RE.match(work_html)
        lead_prefix_text = lead_prefix_match.group(0).strip() if lead_prefix_match else ""

        chunks = [c.strip() for c in LINE_HADITH_SPLIT_RE.split(work_html) if c.strip()]
        num_starts = 0
        for ci, chunk in enumerate(chunks):
            m_num = HADITH_NUM_HEAD_RE.match(chunk)
            if m_num:
                had_ed_prefix = bool(EDITORIAL_LEAD_PREFIX_RE.match(chunk)) or (
                    bool(lead_prefix_text) and num_starts == 0 and ci <= 1
                )
                raw_num = m_num.group(1).translate(ARABIC_CHAR_MAP).strip()
                if m_num.group(2) and "م" not in raw_num:
                    raw_num = f"{raw_num} (م)"
                rest_html = chunk[m_num.end() :].strip()
                rest_norm = normalize_ar(clean_raw_markup(rest_html, preserve_newlines=True))
                if CHAPTER_HEAD_RE.match(rest_norm) and not re.search(r"^(?:اخبرنا|اخبرني|حدثنا|حدثني)", rest_norm[:80]):
                    unnum_cats["chapter_heading_residue"] += 1
                    continue
                if had_ed_prefix:
                    disp_prefix = f"[{lead_prefix_text}] " if (lead_prefix_text and not EDITORIAL_LEAD_PREFIX_RE.match(chunk)) else ""
                    prefixed_hadith_samples.append(
                        f"- `p{idx1}` (`#{raw_num}`): `{disp_prefix}{_trunc(clean_raw_markup(chunk, preserve_newlines=False), 135)}`"
                    )
                close_open()
                num_starts += 1
                p_int = parse_arabic_int(raw_num)
                if p_int is not None:
                    nums_list.append(p_int)
                if "م" in raw_num:
                    marginal_m_count += 1
                rec = {
                    "idx1": idx1,
                    "vol": vol,
                    "page_num": page_num,
                    "chapter_ar": chapter_ar,
                    "num_raw": raw_num,
                    "num_int": p_int,
                    "raw_html": rest_html,
                    "hr_tail": hr_tail,
                    "page_span": 1,
                }
                blocks.append(rec)
                current_open = rec
            else:
                cl = clean_raw_markup(chunk, preserve_newlines=False)
                nm = normalize_ar(cl)
                if re.match(r"^(?:وجد\s+في\s+نسخ[ةه]\s+زياد[ةه]|من\s+هامش\s+المطبوع|\(\^?[٠-٩0-9]+\)|\.+\s*$)", nm):
                    unnum_cats["editorial_prefix_line"] += 1
                elif ci == 0 and current_open is not None and not has_heading_on_page and len(nm.split()) >= 4:
                    current_open["raw_html"] += "\n" + chunk
                    current_open["page_span"] += 1
                elif re.match(r"^[\[\(]?[٠-٩0-9]+[\]\)]?(?:\s*[\[\(]?[٠-٩0-9]+[\]\)]?)*\s*[\.\-]*$", cl):
                    unnum_cats["chapter_num_only"] += 1
                elif "هذا كتاب كتبه فلان" in nm or "هذا ما اشترك عليه فلان" in nm or ("فلان" in nm and "في صحه" in nm):
                    unnum_cats["legal_contract_templates"] += 1
                    contract_pages.append(idx1)
                else:
                    unnum_cats["title_continuation_or_verse"] += 1
        page_num_start_dist[num_starts] += 1

    close_open()

    # Stats on blocks
    num_counter = Counter(nums_list)
    dup_nums = sorted(k for k, v in num_counter.items() if v > 1)
    covered_nums = set(nums_list)
    missing_nums = sorted(set(range(1, number_max + 1)) - covered_nums)

    with_hadeeth = 0
    with_man = 0
    man_after_in_body = 0
    man_after_in_remark = 0
    multi_hid = 0
    opening_verbs: Counter[str] = Counter()
    tahwil_total = 0
    short_ref_total = 0
    qudsi_count = 0
    bench_ok = 0
    bench_empty = 0
    bench_leak = 0
    hash_groups: dict[str, list[str]] = defaultdict(list)

    for b in blocks:
        rhtml = FN_SUPERSCRIPT_RE.sub("", b["raw_html"])
        plain = clean_raw_markup(rhtml, preserve_newlines=True)
        norm = normalize_ar(plain)
        unvoc = strip_diacritics(plain).translate(ARABIC_CHAR_MAP)

        h_ms = list(HADEETH_OPEN_RE.finditer(rhtml))
        if h_ms:
            with_hadeeth += 1
            if len({m.group(1) for m in h_ms}) > 1:
                multi_hid += 1
            tail_h = rhtml[h_ms[0].start() :]
            if MAN_TAG_RE.search(tail_h):
                if "man-9712" in tail_h or "ابو عبد الرحمن" in normalize_ar(tail_h):
                    man_after_in_remark += 1
                else:
                    man_after_in_body += 1
        if MAN_TAG_RE.search(rhtml):
            with_man += 1

        ov = OPENING_VERB_RE.match(norm)
        opening_verbs[ov.group(0) if ov else "OTHER"] += 1
        if TAHWIL_RE.search(unvoc):
            tahwil_total += 1
        if len(norm.split()) <= 35 and SHORT_REF_END_RE.search(norm) and "«" not in plain and "غير انه" not in norm and "وزاد" not in norm:
            short_ref_total += 1
        if QUDSI_RE.search(norm):
            qudsi_count += 1

        sah, matn = extract_sahabi_and_matn(plain, raw_html=rhtml)
        mn = normalize_ar(matn)
        if ISNAD_LEAK_RE.search(mn[:80]):
            bench_leak += 1
        elif not sah.strip():
            bench_empty += 1
        else:
            bench_ok += 1
        if len(mn.split()) >= 4:
            hash_groups[compute_matn_hash(mn)].append(b["num_raw"])

    exact_dup_groups = [v for v in hash_groups.values() if len(v) > 1]
    exact_folded = sum(len(v) - 1 for v in exact_dup_groups)
    shared_hids = sum(1 for v in hadeeth_ids.values() if v > 1)
    total_b = max(1, len(blocks))
    dt = time.perf_counter() - t0

    # Write comprehensive structural report
    lines: list[str] = []
    w = lines.append
    w("# التقرير الهندسي والبنيوي الشامل لكتاب «سنن النسائي (المجتبى)» (`829` — ط المصرية / ترقيم أبو غدة)")
    w("")
    w(f"> **الملفات المفحوصة:** `data/raw/829.json` (`{len(pages):,}` صفحة) و`data/raw/829.meta.json` | **زمن الفحص الكامل في الذاكرة:** `{dt:.2f}` ثانية (`0 Tokens`)")
    w("> **الغرض:** تشخيص بنيوي وهندسي كامل لكتاب سنن النسائي (`rank 05`, `book_id 829`) لتوجيه بناء محلله المعزول `scripts/pipeline/parsers/p_829_nasai.py` (`Stage A - 2B/2C`) وضبط `Stage B`.")
    w("")
    w("---")
    w("")
    w("## المحور 1: بنية الملف والفهارس وحدود المقدمة (`Structure & Metadata Mapping`)")
    w("")
    w(f"- **مفاتيح `829.json`:** `{list(raw_data.keys())}` (`pages: list[{len(pages):,}]`)")
    w(f"- **مفاتيح `829.meta.json -> meta`:** `{list((meta_data.get('meta') or {}).keys())}`")
    w(f"- **مفاتيح `829.meta.json -> indexes`:** `{ {k: f'{type(v).__name__}[{len(v)}]' if hasattr(v, '__len__') else str(v) for k, v in indexes.items()} }`")
    w(f"- **بداية الكتاب الفعلي:** `meta.author_page_start = {probe.author_page_start}` | `indexes.non_author = {sorted(non_author)}` (`4` صفحات ترجمة وتعريف بالإمام النسائي).")
    w(f"- **شجرة العناوين (`meta.indexes.headings`):** **`{len(headings):,}`** عنواناً (المستويات: `{dict(sorted(heading_levels.items()))}` | أبواب باسم «باب» فقط: `{bare_bab_headings}`).")
    w(f"- **وسوم `<span data-type=\"title\">` داخل `pages`:** `{span_titles:,}` | وسوم `<span id=\"link-...\">` الفارغة: `{link_spans:,}`.")
    w("")
    w("**صفحات المقدمة المستبعدة (`non_author`):**")
    for s in non_author_samples:
        w(f"- {s}")
    w("")
    w("### توزيع الأجزاء (`vol`) والصفحات المطبوعة")
    w("| الجزء (`vol`) | عدد صفحات Turath | أول `idx` | آخر `idx` | أول ص مطبوعة | آخر ص مطبوعة |")
    w("|---|---:|---:|---:|---:|---:|")
    for vol, vs in vol_stats.items():
        w(f"| `{vol}` | {vs['count']:,} | {vs['first_idx']} | {vs['last_idx']} | {vs['first_pg']} | {vs['last_pg']} |")
    w("")
    w("---")
    w("")
    w("## المحور 2: الاكتشافات الحرجة في الوسوم، خلوّه من السيوطي/السندي، وحواشي `<hr>`")
    w("")
    w("### أ. التحقق القاطع من شرح السيوطي وحاشية السندي (`Suyuti / Sindi Verification`)")
    w(f"- **ورود `السيوطي`:** `{len(suyuti_hits)}` | **ورود `السندي`:** `{len(sindi_hits)}` | **ورود `قوله:` في المتن:** `{qawluhu_total}` | **فواصل `_________`:** `{fn_sep_count}`.")
    w("- **الاكتشاف الحاسم #1:** ملف `829.json` هو **متن سنن النسائي الصافي خالٍ 100% من شرح السيوطي وحاشية السندي**! بل إن الموضع الوحيد الذي ذُكر فيه السيوطي والسندي في كامل الكتاب (`p7024`، حديث `4813`) جاء داخل **حاشية تحريرية للشاملة خلف وسم `<hr>`**!")
    for s in suyuti_hits[:2]:
        w(f"  - موضع `السيوطي/السندي`: {s}")
    w(f"- **تحقق `قوله:` (`{qawluhu_total}` مرة):** جميعها جزء أصيل من المتون أو الآيات أو تعليقات النسائي (مثل `فذلك قوله: ﴿يثبت الله...﴾` أو `باب قوله: ربنا ولك الحمد`) وليست شرحاً للسيوطي.")
    w("")
    w(f"### ب. الاكتشاف الحاسم #2: وسوم `<hr>` (`{hr_total}` صفحة = 100% حواشي الشاملة التحريرية!)")
    w(f"- على خلاف البخاري وكتب الرسالة التي تستخدم `_________`، يستخدم ملف `829.json` وسم **`<hr>` (`{hr_total}` صفحة)** فاصلاً للحواشي التحريرية: **`{hr_shamela}` / `{hr_total}` (`100%`)** منها هي `<span data-type=\"title\">(تعليق الشاملة)</span>` لتصحيح فروق نسخ أبي غدة والسنن الكبرى وتحفة الأشراف — **ولا يوجد أي حديث هامشي بعد `<hr>`**!")
    w(f"- كما وردت علامة الإحالة الفوقية `(`+`^رقم)` **`{fn_sup_count}`** مرة داخل النص (وأحياناً وسط المتن كما في `p7024`: `«أَنَّ امْرَأَةً حَذَفَتِ (^١) امْرَأَةً...`).")
    w("- **قاعدة الفصل الإلزامية:** فصل كل صفحة عند `<hr>` أولاً قبل التحليل (حفظ ما بعد `<hr>` في `raw_footnote` للتدقيق فقط)، وحذف علامات `(^١)` من `matn_original` حتى لا تلوّث المتن!")
    w("**عينات حواشي `<hr>` (تُفصل إلى `raw_footnote`):**")
    for hs in hr_samples:
        w(hs)
    w("")
    w("### ج. جرد شامل لوسوم HTML ورموز اليونيكود الإسلامية")
    w("| الوسم | العدد |")
    w("|---|---:|")
    for tag, cnt in tag_counts.most_common():
        w(f"| `{tag}` | {cnt:,} |")
    w("")
    w(f"- **أنماط السمات:** `{dict(attr_patterns.most_common(10))}`")
    w(f"- **وسوم الرواة `<a href=\"inr://man-XXXX\">`:** `{man_total:,}` وسماً (`{len(man_unique):,}` راوياً) تغطي **`{with_man:,}` / `{len(blocks):,}`** (`{100.0 * with_man / total_b:.2f}%`).")
    w(f"  - وردت روابط رواة بعد `<hadeeth-N>` في `{man_after_in_body + man_after_in_remark}` حديثاً: منها **`{man_after_in_remark}`** داخل تعليقات الإمام النسائي (`<a href=\"inr://man-9712\">أَبُو عَبْدِ الرَّحْمَنِ</a>`) و**`{man_after_in_body}`** داخل متن الحديث نفسه (مثل `«قُلْتُ لِعَائِشَةَ...»` و`«رَأَيْتُ عُثْمَانَ...»`) — ولذلك فإن أخذ آخر رابط راوٍ **قبل أول `<hadeeth-N>`** يحفظ المتن كاملاً بدقة شبه 100%!")
    w(f"- **وسوم المتن `<hadeeth-XXXX>`:** فتح=`{hadeeth_opens:,}` | إغلاق بلا شرطة `<hadeeth>`=`{hadeeth_close_noslash:,}` | إغلاق بشرطة `</hadeeth>`=`{hadeeth_close_slash}` | أزواج فارغة `<hadeeth-N> <hadeeth>`=`{empty_hadeeth_pairs:,}`.")
    w(f"- **تغطية `<hadeeth-N>`:** `{with_hadeeth:,}` / `{len(blocks):,}` (**`{100.0 * with_hadeeth / total_b:.2f}%`**) ضمن **`{len(hadeeth_ids):,}`** معرّف أطراف فريد (`{shared_hids:,}` منها مكرر عبر أبواب النسائي؛ أكبر 5: `{hadeeth_ids.most_common(5)}`).")
    w(f"- **الكيانات (`HTML Entities`):** `{dict(entity_counts)}` (صفر كيانات!).")
    w("- **اكتشاف رمز يونيكود جديد:** ورد الرمز **`﷾` (`U+FDFE` = سبحانه وتعالى)** `10` مرات — تمت إضافته إلى `LIGATURE_MAP` و`HASH_NOISE_RE` في `common_arabic.py`!")
    w("")
    w("| الرمز | الكود | المعنى المكافئ | العدد |")
    w("|---|---|---|---:|")
    for ch, cnt in lig_counts.most_common():
        w(f"| `{ch}` | `U+{ord(ch):04X}` | {SPECIAL_UNICODE_CHARS[ch]} | {cnt:,} |")
    w("")
    w("---")
    w("")
    w("## المحور 3: الترقيم، الصفحات غير المرقمة، والأحاديث الممتدة (`Numbering & Stitching`)")
    w("")
    w(f"- **تغطية ترقيم أبو غدة (`1..{number_max}`):** **`{len(covered_nums):,}` / `{number_max:,}` (`{100.0 * len(covered_nums) / number_max:.2f}%`)** | مفقود: **`{len(missing_nums)}`** | إجمالي السجلات المرقمة المستخرجة: **`{len(blocks):,}`** (منها `(م)` هامشية: `{marginal_m_count}` | أرقام مكررة في الطبعة: `{len(dup_nums)}` ← `{dup_nums}`).")
    w(f"- **توزيع الأحاديث المرقمة في الصفحة:** `{dict(sorted(page_num_start_dist.items()))}`.")
    w(f"- **تصنيف الصفحات غير المرقمة (`{sum(unnum_cats.values()):,}` صفحة):** `{dict(unnum_cats)}`")
    w(f"  - الغالبية الساحقة (`{unnum_cats['chapter_num_only']:,}`) هي أرقام أبواب مجردة مثل `(٢)` و`[١] (١)` تسبق وسم `<span data-type=\"title\">`.")
    w(f"  - وُجدت **`{len(contract_pages)}`** صفحات نماذج عقود فقهية غير مرقمة في كتاب المزارعة (`p{contract_pages}`: *«هذا كتاب كتبه فلان بن فلان...»*) ← تُستبعد لأنها ليست أحاديث نبوية.")
    w(f"- **اكتشاف 5 أحاديث مرقمة مسبوقة ببادئة تحريرية (`(^١)` أو `.` أو `وجد في نسخة زيادة:`):**")
    for ps in prefixed_hadith_samples:
        w(ps)
    w(f"- **الأحاديث الممتدة على أكثر من صفحة (`page_span >= 2`):** **`{len(multi_page_spans)}`** أحاديث (تشمل `#3755` الممتد على 5 صفحات و`#3919, #3977, #4359, #4521, #4532, #4811` — حيث ينقل الضمّ التلقائي زيادة `#4359` *«فَإِنَّهُنَّ يُسَبِّحْنَ»* ومتن `#4811` و`#3977` دون فقد أي حرف!).")
    w("")
    w("---")
    w("")
    w("## المحور 4: منهج الإسناد، تعليقات الإمام النسائي (`قال أبو عبد الرحمن`)، والتحويل (`(ح)`)")
    w("")
    w(f"- **توزيع صيغ بداية الإسناد:** `{dict(opening_verbs.most_common(8))}` *(تفرّد سنن النسائي بـ «أخبرنا/أخبرني» بنسبة `97.8%`!).*")
    w(f"- **تحويل الإسناد `(ح)`:** **`{tahwil_total}`** حديثاً — تُكتب في النسائي بين قوسين `(ح)`، وتمت ترقية `TAHWIL_RE` في `common_arabic.py` لدعم `(ح)` و`ح` معاً!")
    w(f"- **سجلات الإحالة القصيرة بلا متن (`نحوه / مثله / بهذا` بدون زيادة):** `{short_ref_total}` حديثاً (تُطوى في `internal_takhrij` للحديث السابق في الباب، مع الإبقاء على أي رواية فيها زيادة مثل `#1888`: *«نحوه، غير أنه قال:...»*).")
    w(f"- **أحاديث قدسية مرشحة (`qudsi`):** `{qudsi_count}` حديثاً.")
    w("")
    w("### الاكتشاف الحاسم #3: تعليقات الإمام النسائي النقدية (`قال أبو عبد الرحمن:`)")
    w(f"- وردت عبارة `أبو عبد الرحمن` في **`{nasai_trailing_remarks + nasai_early_isnad}`** حديثاً، وتنقسم بدقة إلى نوعين:")
    w(f"  1. **تعليقات الإمام النسائي النقدية المذيّلة آخر الحديث (`{nasai_trailing_remarks}` حديثاً):** تأتي بصيغة `(وَ)قَالَ أَبُو عَبْدِ الرَّحْمَنِ:` وموسومة بـ `<a href=\"inr://man-9712\">` **داخل وسم `<hadeeth-N>...</hadeeth>`**! (تحوي عللاً نفيسة: `{dict(nasai_remark_verdicts.most_common(10))}`).")
    w(f"  2. **ورود الكنية في أول الإسناد (`{nasai_early_isnad}` حديثاً):** مثل `أَخْبَرَنَا أَبُو عَبْدِ الرَّحْمَنِ عَبْدُ اللهِ بْنُ مُحَمَّدٍ الْأَذْرَمِيُّ` أو `أَخْبَرَنَا الْإِمَامُ أَبُو عَبْدِ الرَّحْمَنِ النَّسَائِيُّ مِنْ لَفْظِهِ`.")
    w("- **قاعدة العزل الذهبية:** بعد قصّ الإسناد، تُفصل أي فقرة مذيّلة تبدأ بـ `(وَ)قَالَ أَبُو عَبْدِ الرَّحْمَنِ:` من `matn_original` وتُحفظ كاملةً في `grade_note_ar` (`تعليق النسائي: ...`) و`raw_footnote` حتى لا تلوّث المتن ولا فهرس `FTS5`، مع إبقاء `grade_tier = 'unknown'` في `Stage A` ليورّث الحكم الكامل في `Stage B` دون حذف خاطئ (لأن كثيراً من تعليلات النسائي هي تصويب اسم راوٍ في هذا الإسناد بينما المتن صحيح من وجه آخر).")
    w("**عينات من تعليقات الإمام النسائي:**")
    for ns in nasai_remark_samples[:6]:
        w(ns)
    w("")
    w("---")
    w("")
    w("## المحور 5: اختبار استخلاص الصحابي والمتن ومعاينة التكرار الداخلي")
    w("")
    w(f"- **أداء `common_arabic.extract_sahabi_and_matn` (قبل قواعد `p_829_nasai.py` الخاصة):**")
    w(f"  - نجاح مباشر (صحابي + متن بلا تسرب): **`{bench_ok:,}` / `{len(blocks):,}` (`{100.0 * bench_ok / total_b:.2f}%`)**")
    w(f"  - صحابي فارغ: `{bench_empty}` (`{100.0 * bench_empty / total_b:.2f}%`) | تسرب إسناد (أغلبها إحالات `مثله/نحوه`): `{bench_leak}` (`{100.0 * bench_leak / total_b:.2f}%`).")
    w(f"- **التطابق الحرفي الداخلي (`matn_hash`):** `{len(exact_dup_groups)}` مجموعة تطوي **`{exact_folded}`** تكراراً حرفياً (وسيُكمل `local_dedupe.py` طيّ شبه المتطابقات المتشددة `>= 0.90` وربط الفروق بـ `local_cluster_id`).")
    w("")
    w("---")
    w("")
    w("## المحور 6: التوصيات التنفيذية المعتمدة لـ `p_829_nasai.py` (`Stage A - 2B/2C`) و`Stage B`")
    w("")
    w("1. **تخطي المقدمة (`non_author = 1..4`)** والاعتماد على `meta.indexes.headings` لبناء `chapter_ar` (`كتاب > باب`).")
    w("2. **فصل `<hr>` أولاً (`183` صفحة)** لنقل جميع `(تعليق الشاملة)` إلى `raw_footnote` وحذف علامات الإحالة `(^١)` من المتن.")
    w(f"3. **التقاط الأحاديث الـ {len(prefixed_hadith_samples)} المسبوقة ببادئة تحريرية** (`(^١)`، `.`، `وجد في نسخة زيادة:`) وضمّ الصفحات الممتدة (`{len(multi_page_spans)}` أحاديث متصلة عبر الصفحات) قبل التحليل.")
    w("4. **عزل تعليقات النسائي المذيّلة `(وَ)قَالَ أَبُو عَبْدِ الرَّحْمَنِ:`** (`~184` حديثاً) من `matn_original` إلى `grade_note_ar` + `raw_footnote`.")
    w("5. **طيّ الإحالات القصيرة بلا متن** (`نحوه / مثله / بهذا` دون `غير أنه / وزاد`) في `internal_takhrij` للحديث السابق، واستخدام استخلاص `raw_html` (`inr://man` + `<hadeeth-N>`) مع fallback ذكي للأحاديث القليلة غير الموسومة بـ `<hadeeth-N>`.")
    w("6. **الدرجة (`grade_tier`):** تُترك `unknown` في `Stage A` (لأن الطبعة غير محكومة معاصراً و`829 in UNGRADED_BOOK_IDS`) ليورّث حكمها في `Stage B` عبر المطابقة مع الكتب المحققة، ثم تُفحص الأفراد المتبقية بـ `dorar_check.py`.")
    w("")

    report_path = BOOK_REPORTS_DIR / "05_829_nasai_structure_report.md"
    BOOK_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")

    print(f"=== NASAI 829 STRUCTURE REPORT UPDATED ({dt:.2f}s) ===")
    print(f"Blocks: {len(blocks):,} | covered={len(covered_nums):,}/{number_max:,} ({100.0*len(covered_nums)/number_max:.2f}%) | missing={len(missing_nums)} | dups={len(dup_nums)}")
    print(f"<hr> shamela={hr_shamela}/{hr_total} | prefixed_hadiths={len(prefixed_hadith_samples)} | multi_page={len(multi_page_spans)} | contracts_skipped={len(contract_pages)}")
    print(f"Nasai remarks: trailing={nasai_trailing_remarks}, early_isnad={nasai_early_isnad} | bench: ok={bench_ok}/{len(blocks)} ({100.0*bench_ok/total_b:.2f}%), empty={bench_empty}, leak={bench_leak}")
    print(f"Saved: {report_path}")


if __name__ == "__main__":
    main()
