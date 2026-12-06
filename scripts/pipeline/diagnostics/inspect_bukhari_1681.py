from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import html
import json
from pathlib import Path
import re
import time
from typing import Any

from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    compute_matn_hash,
    extract_sahabi_and_matn,
    normalize_ar,
    strip_diacritics,
)
from scripts.pipeline.common_models import BOOK_REPORTS_DIR, RAW_DIR

BOOK_ID = 1681
BOOK_JSON_PATH = RAW_DIR / f"{BOOK_ID}.json"
META_JSON_PATH = RAW_DIR / f"{BOOK_ID}.meta.json"
REPORT_PATH = BOOK_REPORTS_DIR / "structure" / "01_bukhari_1681_report.md"

# --- Regex patterns ---
ANY_TAG_RE = re.compile(r"<(/?)([a-zA-Z0-9_-]+)([^>]*)>")
MAN_LINK_RE = re.compile(r'<a\s+href="inr://man-(\d+)">(.*?)</a>', re.S)
HADEETH_OPEN_RE = re.compile(r"<hadeeth-(\d+)>")
HADEETH_PAIR_RE = re.compile(r"<hadeeth-(\d+)>(.*?)(?:</?hadeeth>)", re.S)
TITLE_SPAN_RE = re.compile(
    r'<span\s+data-type="title"(?:\s+id="([^"]+)")?(?:\s+data-level="(\d+)")?[^>]*>(.*?)</span>',
    re.S,
)
LINK_ANCHOR_SPAN_RE = re.compile(r'<span\s+id="link-\d+">\s*</span>')
ENTITY_RE = re.compile(r"&[a-zA-Z0-9#]+;")
PRINT_PAGE_MARK_RE = re.compile(r"⦗([^⦘]+)⦘")
QURAN_VERSE_RE = re.compile(r"﴿([^﴾]+)﴾")

# Numbered hadith start: allows optional leading <hadeeth-N> tag and optional "(م)" marginal marker
HADITH_START_TOKEN = (
    r"(?:^|\n)[ \t]*(?:<hadeeth-\d+>[ \t]*)?"
    r"([0-9٠-٩]+(?:\s*[-–ـ،,/]\s*[0-9٠-٩]+)?)"
    r"(\s*\(م\))?\s*[-–ـ]\s+"
)
SEGMENT_RE = re.compile(
    r'(<span\s+data-type="title"[^>]*>.*?</span>)'
    r"|(" + HADITH_START_TOKEN + r")",
    re.S,
)
# Inline sub-number inside a running hadith Matn (e.g. "... كِلَانَا جُنُبٌ، ٣٠٠ - وَكَانَ يَأْمُرُنِي ...")
INLINE_SUBNUM_RE = re.compile(r"(?:[،,:؛\.\s»\"\)])([0-9٠-٩]{1,4})\s*[-–ـ]\s+(?=[\u0621-\u064A<«\"])")

FOOTNOTE_LINE_RE = re.compile(r"(?:^|\n)[ \t]*(?:_{5,}|─{5,}|-{5,}|<hr\s*/?>)[ \t]*(?:\n|$)")
PAREN_FN_RE = re.compile(r"\(\^?[0-9٠-٩]+\)")
SHAMELA_FN_START_RE = re.compile(r"^\s*(?:\(\^?[0-9٠-٩]+\)|\(تعليق\s+الشاملة\))")
ATRAF_RE = re.compile(r"أطرافه|تحفة الأشراف|اليونينية|فتح الباري|تعليق الشاملة")

# Islamic Unicode ligatures & special symbols
LIGATURE_CATALOG: dict[str, tuple[str, str]] = {
    "\ufdfa": ("ﷺ", "صلى الله عليه وسلم"),
    "\ufdfb": ("ﷻ", "جل جلاله"),
    "\ufdfd": ("﷽", "بسم الله الرحمن الرحيم"),
    "\ufd40": ("﵀", "رحمه الله"),
    "\ufd41": ("﵁", "رضي الله عنه"),
    "\ufd42": ("﵂", "رضي الله عنها"),
    "\ufd43": ("﵃", "رضي الله عنهم"),
    "\ufd44": ("﵄", "رضي الله عنهما"),
    "\ufd45": ("﵅", "رضي الله عنهن"),
    "\ufd47": ("﵇", "عليه السلام"),
    "\ufd48": ("﵈", "عليهما السلام"),
    "\ufd49": ("﵉", "عليهم السلام"),
    "\ufd4a": ("﵊", "عليه الصلاة والسلام"),
    "\ufd4c": ("﵌", "صلى الله عليه وسلم (بديل)"),
    "\ufd4d": ("﵍", "عليهما الصلاة والسلام"),
    "\ufd4e": ("﵎", "تبارك وتعالى"),
    "\ufd4f": ("﵏", "رحمهم الله"),
    "\ufdff": ("﷿", "عز وجل"),
    "\u2997": ("⦗", "قوس ترقيم الصفحة المطبوعة (فتح)"),
    "\u2998": ("⦘", "قوس ترقيم الصفحة المطبوعة (إغلاق)"),
    "\ufd3e": ("﴾", "قوس آية قرآنية (إغلاق)"),
    "\ufd3f": ("﴿", "قوس آية قرآنية (فتح)"),
}

LIGATURE_EXPANSION_MAP: dict[str, str] = {
    "\ufdfa": " صلى الله عليه وسلم ",
    "\ufdfb": " جل جلاله ",
    "\ufdfd": " بسم الله الرحمن الرحيم ",
    "\ufd40": " رحمه الله ",
    "\ufd41": " رضي الله عنه ",
    "\ufd42": " رضي الله عنها ",
    "\ufd43": " رضي الله عنهم ",
    "\ufd44": " رضي الله عنهما ",
    "\ufd45": " رضي الله عنهن ",
    "\ufd47": " عليه السلام ",
    "\ufd48": " عليهما السلام ",
    "\ufd49": " عليهم السلام ",
    "\ufd4a": " عليه الصلاة والسلام ",
    "\ufd4c": " صلى الله عليه وسلم ",
    "\ufd4e": " تبارك وتعالى ",
    "\ufd4f": " رحمهم الله ",
    "\ufdff": " عز وجل ",
}

TAHWIL_RE = re.compile(
    r"(?:^|\s)ح\s+(?:وحدثنا|وحدثني|حدثنا|حدثني|واخبرنا|اخبرنا|وقال|قال)\b"
)
TRAILING_MUTABAAH_RE = re.compile(
    r"(?:[\n\.\:،؛»\"]\s*|\b)(?:تابعه|تابعهما|تابعهم|رواه|ورواه|قال ابو عبد الله|وقال ابو عبد الله|وقال الليث|وقال عفان|وقال ابراهيم|وقال غيره|وقال يونس|وقال معمر|وقال شعيب|زاد فيه|وزاد فيه|وزاد غيره)\b"
)
SHORT_NO_MATN_REF_RE = re.compile(
    r"(?:نحوه|بنحوه|مثله|بمثله|بهذا|بهذا الاسناد|بهذا الحديث|نحو هذا|نحو حديث|مثل حديث|بمثل حديث|بمثل هذا)\s*$"
)
HADEETH_CLOSE_ANY_RE = re.compile(r"</?hadeeth>")
QUDSI_RE = re.compile(
    r"(?:يقول الله|قال الله|يقول ربكم|فيما يروي عن ربه|فيما يرويه عن ربه)\s*(?:تعالي|عز وجل|تبارك وتعالي|تبارك)?"
)
MUALLAQ_CUE_RE = re.compile(
    r"(?:^|\n)\s*(?:وقال|ويذكر عن|ويروي عن|يذكر عن|يروي عن|ويقال|قال النبي|وقال النبي)\b"
)
FAMOUS_TABIIN_RE = re.compile(
    r"\b(?:الحسن|مجاهد|عطاء|ابراهيم|الزهري|قتاده|الشعبي|عكرمه|طاوس|سعيد بن المسيب|سعيد بن جبير|ابن سيرين|عمر بن عبد العزيز|النخعي|مسروق|علقمه|مكحول|سفيان|مالك|سالم|نافع|عروه)\b"
)
FAMOUS_SAHABA_RE = re.compile(
    r"\b(?:ابن عباس|ابن عمر|ابن مسعود|ابو هريره|عائشه|عمر بن الخطاب|عمر|ابو بكر|عثمان|علي|انس|جابر|ابو سعيد|ابو موسي|معاذ|حذيفه|زيد بن ثابت|ابو ذر|ابو الدرداء|ام سلمه|اسماء|البراء|سهل بن سعد|عبد الله بن عمرو|سعد بن ابي وقاص)\b"
)

STOPWORDS = {
    "في", "من", "الي", "علي", "عن", "ان", "ما", "لا", "هو", "هي", "كان", "قال",
    "فقال", "رسول", "الله", "صلي", "عليه", "وسلم", "يا", "بن", "ابن", "ابي", "ابو",
    "رضي", "عنه", "عنها", "عنهما", "عنهم", "ثم", "او", "و", "ف", "ب", "ل", "هذا",
    "هذه", "ذلك", "التي", "الذي", "الذين", "اذا", "حتي", "لم", "لن", "قد", "لقد",
    "انه", "انها", "انا", "انت", "نحن", "هم", "له", "لها", "لهم", "به", "بها",
    "فيه", "فيها", "منه", "منها", "منهم", "عليه", "عليها", "عليهم", "اليه", "اليها",
    "قالت", "يقول", "تقول", "فقالت", "النبي", "صلى", "تعالي", "عز", "وجل", "تبارك",
}


def to_ascii_digits(s: str) -> str:
    return s.translate(ARABIC_CHAR_MAP)


def strip_html(raw: str, *, expand_ligatures: bool = False) -> str:
    txt = html.unescape(raw)
    txt = PRINT_PAGE_MARK_RE.sub(" ", txt)
    txt = ANY_TAG_RE.sub("", txt)
    if expand_ligatures:
        for k, v in LIGATURE_EXPANSION_MAP.items():
            txt = txt.replace(k, v)
    return re.sub(r"[ \t]+", " ", txt).strip()


def truncate(s: str, limit: int = 230) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= limit else s[:limit] + "…"


@dataclass
class ExtractedHadith:
    num_raw: str
    num_ints: list[int]
    is_marginal_m: bool
    from_below_fn_sep: bool
    start_page_idx: int
    end_page_idx: int
    vol: str
    print_page: int | None
    chapter_ar: str
    raw_html: str
    editorial_footnotes: list[str] = field(default_factory=list)
    inline_subnums: list[int] = field(default_factory=list)
    plain_text: str = ""
    plain_expanded: str = ""
    hadeeth_tag_ids: list[str] = field(default_factory=list)
    hadeeth_tag_matn: str = ""
    man_links_before_matn: list[tuple[str, str]] = field(default_factory=list)
    man_links_inside_matn: list[tuple[str, str]] = field(default_factory=list)
    all_man_links: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class TarjamahBlock:
    page_idx: int
    vol: str
    print_page: int | None
    chapter_ar: str
    raw_html: str
    plain_text: str
    categories: list[str]


def main() -> int:
    t0 = time.perf_counter()
    book_data = json.loads(BOOK_JSON_PATH.read_text(encoding="utf-8"))
    meta_data = json.loads(META_JSON_PATH.read_text(encoding="utf-8"))

    pages: list[dict[str, Any]] = book_data.get("pages") or []
    meta = meta_data.get("meta") or {}
    indexes = meta_data.get("indexes") or {}

    # =========================================================================
    # AXIS 1: Structure & Metadata Mapping
    # =========================================================================
    book_top_keys = {
        k: (f"list[{len(v)}]" if isinstance(v, list) else f"{type(v).__name__}({str(v)[:60]})")
        for k, v in book_data.items()
    }
    meta_keys = list(meta.keys())
    index_keys = {
        k: (f"{type(v).__name__}[{len(v)}]" if hasattr(v, "__len__") else str(v))
        for k, v in indexes.items()
    }

    page_key_combos: Counter[tuple[str, ...]] = Counter()
    vol_stats: dict[str, dict[str, Any]] = {}
    none_page_count = 0
    for idx, pg in enumerate(pages):
        page_key_combos[tuple(sorted(pg.keys()))] += 1
        vol = str(pg.get("vol"))
        pnum = pg.get("page")
        if pnum is None:
            none_page_count += 1
        if vol not in vol_stats:
            vol_stats[vol] = {"count": 0, "first_idx": idx, "last_idx": idx, "min_pg": pnum, "max_pg": pnum}
        st = vol_stats[vol]
        st["count"] += 1
        st["last_idx"] = idx
        if isinstance(pnum, int):
            st["min_pg"] = pnum if st["min_pg"] is None else min(st["min_pg"], pnum)
            st["max_pg"] = pnum if st["max_pg"] is None else max(st["max_pg"], pnum)

    headings: list[dict[str, Any]] = indexes.get("headings") or []
    heading_levels = Counter(h.get("level") for h in headings)
    bare_bab_headings = [h for h in headings if normalize_ar(h.get("title") or "") == "باب"]
    empty_title_headings = [h for h in headings if not (h.get("title") or "").strip()]
    non_author = indexes.get("non_author") or []
    author_page_start = meta.get("author_page_start")

    # Authoritative start of Kitab Bad' al-Wahy from meta.indexes.headings
    first_kitab_idx = None
    for h in headings:
        if "بدء الوحي" in normalize_ar(h.get("title") or "") and isinstance(h.get("page"), int):
            first_kitab_idx = h["page"] - 1
            break
    first_hadith_idx = None
    for idx, pg in enumerate(pages):
        if re.search(r"(?:^|\n)\s*[1١]\s*[-–ـ]\s+.*الحميدي", strip_diacritics(pg.get("text") or "").translate(ARABIC_CHAR_MAP)):
            first_hadith_idx = idx
            break

    # Span title & link-anchor stats
    span_titles_total = 0
    span_with_id = 0
    span_with_level = 0
    span_without_level = 0
    bare_bab_spans = 0
    link_anchor_spans = 0
    for pg in pages:
        txt = pg.get("text") or ""
        link_anchor_spans += len(LINK_ANCHOR_SPAN_RE.findall(txt))
        for m in TITLE_SPAN_RE.finditer(txt):
            span_titles_total += 1
            if m.group(1):
                span_with_id += 1
            if m.group(2):
                span_with_level += 1
            else:
                span_without_level += 1
            if normalize_ar(m.group(3)) == "باب":
                bare_bab_spans += 1

    # =========================================================================
    # AXIS 2: HTML Tags, Entities & Islamic Ligatures
    # =========================================================================
    tag_counter: Counter[str] = Counter()
    tag_attr_patterns: Counter[str] = Counter()
    entity_counter: Counter[str] = Counter()
    ligature_counter: Counter[str] = Counter()
    non_ascii_special_counter: Counter[str] = Counter()
    man_ids_distinct: set[str] = set()
    total_man_links = 0
    total_hadeeth_opens = 0
    distinct_hadeeth_ids: set[str] = set()
    hadeeth_close_slash = 0
    hadeeth_close_noslash = 0

    for pg in pages:
        txt = pg.get("text") or ""
        for slash, tname, attrs in ANY_TAG_RE.findall(txt):
            base = "hadeeth-N" if tname.startswith("hadeeth-") else tname
            tag_counter[f"<{slash}{base}>"] += 1
            if not slash:
                if tname.startswith("hadeeth-"):
                    total_hadeeth_opens += 1
                    distinct_hadeeth_ids.add(tname.split("-", 1)[1])
                elif tname == "hadeeth":
                    hadeeth_close_noslash += 1
                else:
                    norm_attr = re.sub(r'="[^"]*"', '="..."', attrs.strip())
                    tag_attr_patterns[f"<{base}{' ' + norm_attr if norm_attr else ''}>"] += 1
            elif tname == "hadeeth":
                hadeeth_close_slash += 1

        for mid, _ in MAN_LINK_RE.findall(txt):
            total_man_links += 1
            man_ids_distinct.add(mid)

        for ent in ENTITY_RE.findall(txt):
            entity_counter[ent] += 1

        for ch in LIGATURE_CATALOG:
            cnt = txt.count(ch)
            if cnt:
                ligature_counter[ch] += cnt

        for ch in txt:
            cp = ord(ch)
            if (0xFD30 <= cp <= 0xFDFF or 0x2990 <= cp <= 0x299F) and ch not in LIGATURE_CATALOG:
                non_ascii_special_counter[f"{ch} (U+{cp:04X})"] += 1

    # =========================================================================
    # AXIS 6 pre-scan: Split _________ editorial footnotes vs marginal variant hadiths
    # =========================================================================
    fn_sep_pages = 0
    fn_editorial_pages = 0
    fn_marginal_hadith_pages = 0
    fn_other_pages = 0
    hr_pages = 0
    paren_fn_pages = 0
    atraf_mentions = Counter()
    print_page_markers_total = 0
    fn_editorial_samples: list[tuple[int, str, int | None, str]] = []
    fn_marginal_samples: list[tuple[int, str, int | None, str]] = []
    fn_other_samples: list[tuple[int, str, int | None, str]] = []

    for idx, pg in enumerate(pages):
        txt = pg.get("text") or ""
        print_page_markers_total += len(PRINT_PAGE_MARK_RE.findall(txt))
        if "<hr" in txt.lower():
            hr_pages += 1
        if PAREN_FN_RE.search(txt):
            paren_fn_pages += 1
        for m in ATRAF_RE.findall(txt):
            atraf_mentions[m] += 1

        m_sep = FOOTNOTE_LINE_RE.search(txt)
        if m_sep:
            fn_sep_pages += 1
            below = txt[m_sep.end() :].strip()
            if SHAMELA_FN_START_RE.match(below):
                fn_editorial_pages += 1
                if len(fn_editorial_samples) < 4:
                    fn_editorial_samples.append((idx, str(pg.get("vol")), pg.get("page"), truncate(strip_html(below), 220)))
            elif re.match(r"^(?:<hadeeth-\d+>\s*)?[0-9٠-٩]+\s*(?:\(م\))?\s*[-–ـ]", below):
                fn_marginal_hadith_pages += 1
                if len(fn_marginal_samples) < 4:
                    fn_marginal_samples.append((idx, str(pg.get("vol")), pg.get("page"), truncate(strip_html(below), 220)))
            else:
                fn_other_pages += 1
                if len(fn_other_samples) < 7:
                    fn_other_samples.append((idx, str(pg.get("vol")), pg.get("page"), truncate(strip_html(below), 220)))

    # =========================================================================
    # AXIS 3 & 4: Stitch Numbered Hadiths (handling (م), <hadeeth-N>NUM, and _________ footnotes)
    # =========================================================================
    scan_start_idx = first_kitab_idx if first_kitab_idx is not None else 8
    headings_by_1based_pg: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for h in headings:
        if isinstance(h.get("page"), int):
            headings_by_1based_pg[h["page"]].append(h)

    active_levels: dict[int, str] = {}

    def update_heading_stack(page_idx_0: int) -> str:
        for h in headings_by_1based_pg.get(page_idx_0 + 1, []):
            lvl = int(h.get("level") or 1)
            title = html.unescape(str(h.get("title") or "")).strip()
            active_levels[lvl] = title
            for k in [k for k in active_levels if k > lvl]:
                del active_levels[k]
        return " > ".join(active_levels[k] for k in sorted(active_levels) if active_levels[k])

    for pre_i in range(scan_start_idx):
        update_heading_stack(pre_i)

    hadiths: list[ExtractedHadith] = []
    tarajim_blocks: list[TarjamahBlock] = []
    pages_hadith_counts: Counter[int] = Counter()

    current_hadith: ExtractedHadith | None = None
    in_tarjamah_after_title = False
    current_tarjamah_parts: list[str] = []
    current_tarjamah_meta: tuple[int, str, int | None, str] | None = None

    def flush_hadith() -> None:
        nonlocal current_hadith
        if current_hadith is not None:
            hadiths.append(current_hadith)
            current_hadith = None

    def classify_tarjamah(raw_t: str, plain_t: str) -> list[str]:
        cats: list[str] = []
        norm_t = normalize_ar(plain_t)
        if QURAN_VERSE_RE.search(raw_t):
            cats.append("quran_verse")
        if HADEETH_OPEN_RE.search(raw_t):
            cats.append("has_hadeeth_tag")
        if MUALLAQ_CUE_RE.search(norm_t) or "رسول الله" in norm_t or "النبي" in norm_t:
            if "قال النبي" in norm_t or "رسول الله" in norm_t or "النبي" in norm_t:
                cats.append("muallaq_marfu")
            else:
                cats.append("muallaq_cue")
        if any(ch in raw_t for ch in ("\ufd41", "\ufd42", "\ufd43", "\ufd44", "\ufd45")) or FAMOUS_SAHABA_RE.search(norm_t):
            if "muallaq_marfu" not in cats:
                cats.append("mawquf_candidate")
        if FAMOUS_TABIIN_RE.search(norm_t) and "muallaq_marfu" not in cats:
            cats.append("maqtu_candidate")
        if not cats:
            cats.append("editorial_or_lexical_note")
        return cats

    def flush_tarjamah() -> None:
        nonlocal in_tarjamah_after_title, current_tarjamah_parts, current_tarjamah_meta
        if current_tarjamah_parts and current_tarjamah_meta is not None:
            raw_t = "\n".join(p for p in current_tarjamah_parts if p.strip()).strip()
            plain_t = strip_html(raw_t, expand_ligatures=True)
            if plain_t:
                cats = classify_tarjamah(raw_t, plain_t)
                pidx, v, pnum, chap = current_tarjamah_meta
                tarajim_blocks.append(TarjamahBlock(pidx, v, pnum, chap, raw_t, plain_t, cats))
        in_tarjamah_after_title = False
        current_tarjamah_parts = []
        current_tarjamah_meta = None

    last_hadith_num_seen = 0
    for idx in range(scan_start_idx, len(pages)):
        pg = pages[idx]
        raw_pg_txt = pg.get("text") or ""
        vol = str(pg.get("vol") or "")
        pnum = pg.get("page") if isinstance(pg.get("page"), int) else None
        chapter_ar = update_heading_stack(idx)

        # Strip Shamela editorial footnotes below _________ while keeping marginal numbered hadiths!
        editorial_fn_text = ""
        from_below_fn = False
        m_sep = FOOTNOTE_LINE_RE.search(raw_pg_txt)
        if m_sep:
            above = raw_pg_txt[: m_sep.start()]
            below = raw_pg_txt[m_sep.end() :].strip()
            if SHAMELA_FN_START_RE.match(below):
                txt = above
                editorial_fn_text = below
            else:
                # Marginal hadith placed below _________ (strip dotted placeholder line '. . . .')
                above_clean = re.sub(r"[\.\s]+$", "", above)
                txt = (above_clean + "\n" + below).strip()
                from_below_fn = True
        else:
            txt = raw_pg_txt

        # If a new heading appeared in meta on this page WITHOUT a <span data-type="title">, flush open hadith
        if headings_by_1based_pg.get(idx + 1) and 'data-type="title"' not in txt:
            flush_hadith()
            flush_tarjamah()
            in_tarjamah_after_title = True
            current_tarjamah_meta = (idx, vol, pnum, chapter_ar)

        hadiths_started_on_page = 0
        pos = 0
        for m in SEGMENT_RE.finditer(txt):
            before = txt[pos : m.start()]
            if before.strip():
                if in_tarjamah_after_title:
                    current_tarjamah_parts.append(before)
                elif current_hadith is not None:
                    current_hadith.raw_html += "\n" + before
                    current_hadith.end_page_idx = idx

            if m.group(1):
                flush_hadith()
                flush_tarjamah()
                in_tarjamah_after_title = True
                current_tarjamah_meta = (idx, vol, pnum, chapter_ar)
            else:
                num_prefix = m.group(2)
                num_str = m.group(3)
                is_marg_m = bool(m.group(4))
                num_ints = [int(x) for x in re.findall(r"\d+", to_ascii_digits(num_str))]
                first_n = num_ints[0] if num_ints else -1

                is_valid_hadith_num = (
                    1 <= first_n <= 7563
                    and (last_hadith_num_seen == 0 or first_n >= last_hadith_num_seen - 20)
                    and (first_n <= last_hadith_num_seen + 80 or last_hadith_num_seen == 0)
                )
                if is_valid_hadith_num:
                    flush_tarjamah()
                    flush_hadith()
                    last_hadith_num_seen = max(last_hadith_num_seen, num_ints[-1])
                    hadiths_started_on_page += 1
                    current_hadith = ExtractedHadith(
                        num_raw=to_ascii_digits(num_str).strip() + (" (م)" if is_marg_m else ""),
                        num_ints=num_ints,
                        is_marginal_m=is_marg_m,
                        from_below_fn_sep=from_below_fn,
                        start_page_idx=idx,
                        end_page_idx=idx,
                        vol=vol,
                        print_page=pnum,
                        chapter_ar=chapter_ar,
                        raw_html=num_prefix.lstrip("\n"),
                    )
                else:
                    if in_tarjamah_after_title:
                        current_tarjamah_parts.append(num_prefix)
                    elif current_hadith is not None:
                        current_hadith.raw_html += num_prefix
                        current_hadith.end_page_idx = idx
            pos = m.end()

        tail = txt[pos:]
        if tail.strip():
            if in_tarjamah_after_title:
                current_tarjamah_parts.append(tail)
            elif current_hadith is not None:
                current_hadith.raw_html += "\n" + tail
                current_hadith.end_page_idx = idx

        if editorial_fn_text and current_hadith is not None:
            current_hadith.editorial_footnotes.append(editorial_fn_text)

        if idx >= (first_hadith_idx or 9):
            pages_hadith_counts[hadiths_started_on_page] += 1

    flush_hadith()
    flush_tarjamah()

    # =========================================================================
    # Enrich hadiths, detect inline sub-numbers (like 299 -> 300, 301), run benchmarks
    # =========================================================================
    all_seen_nums: list[int] = []
    marginal_m_hadiths: list[ExtractedHadith] = []
    compound_nums: list[tuple[str, int, str]] = []
    inline_subnum_hadiths: list[tuple[str, list[int], str]] = []
    span_pages_hist: Counter[int] = Counter()
    longest_span_hadiths: list[tuple[int, str, str]] = []

    hadiths_with_hadeeth_tag = 0
    hadiths_without_hadeeth_tag: list[ExtractedHadith] = []
    hadiths_with_multi_hadeeth_tags = 0
    hadiths_with_man_links = 0
    man_links_inside_matn_count = 0
    hadeeth_id_to_nums: dict[str, list[str]] = defaultdict(list)

    tahwil_hadiths: list[ExtractedHadith] = []
    trailing_mutabaah_hadiths: list[tuple[ExtractedHadith, str]] = []
    after_hadeeth_tail_hadiths: list[tuple[ExtractedHadith, str]] = []
    short_ref_only_hadiths: list[ExtractedHadith] = []
    qudsi_hadiths: list[ExtractedHadith] = []
    numbered_mawquf_candidates: list[ExtractedHadith] = []

    bench_a = Counter()
    bench_a_failures: list[tuple[str, str, str, str]] = []
    bench_b = Counter()
    bench_b_empty_sahabi_samples: list[tuple[str, str, str]] = []
    bench_a_tahwil_ok = 0
    bench_a_tahwil_fail = 0
    bench_b_tahwil_ok = 0
    bench_b_tahwil_fail = 0

    clean_matns_for_dedupe: list[tuple[str, str, str, list[str]]] = []

    for h in hadiths:
        if h.is_marginal_m:
            marginal_m_hadiths.append(h)

        # Strip leading header number (keeping any leading <hadeeth-N> tag!)
        lead_m = re.match(
            r"^[ \t]*(<hadeeth-\d+>[ \t]*)?[0-9٠-٩]+(?:\s*[-–ـ،,/]\s*[0-9٠-٩]+)?(?:\s*\(م\))?\s*[-–ـ]\s+",
            h.raw_html,
        )
        if lead_m:
            prefix_tag = lead_m.group(1) or ""
            body_html = prefix_tag + h.raw_html[lead_m.end() :]
        else:
            body_html = h.raw_html

        h.plain_text = strip_html(body_html, expand_ligatures=False)
        h.plain_expanded = strip_html(body_html, expand_ligatures=True)

        # Detect inline sub-numbers (e.g., 300 - , 301 - inside 299)
        base_n = h.num_ints[-1]
        for sm in INLINE_SUBNUM_RE.finditer(h.plain_text):
            sub_n = int(to_ascii_digits(sm.group(1)))
            if base_n < sub_n <= base_n + 6 and sub_n not in h.num_ints:
                h.inline_subnums.append(sub_n)
                base_n = sub_n
        if h.inline_subnums:
            inline_subnum_hadiths.append((h.num_raw, h.inline_subnums, truncate(h.plain_expanded, 140)))

        all_seen_nums.extend(h.num_ints)
        all_seen_nums.extend(h.inline_subnums)
        if len(h.num_ints) > 1:
            compound_nums.append((h.num_raw, h.start_page_idx, truncate(h.plain_expanded, 120)))

        span = h.end_page_idx - h.start_page_idx + 1
        span_pages_hist[span] += 1
        if span >= 3:
            longest_span_hadiths.append((span, h.num_raw, h.chapter_ar))

        h.all_man_links = [(mid, strip_html(mtxt)) for mid, mtxt in MAN_LINK_RE.findall(body_html)]
        if h.all_man_links:
            hadiths_with_man_links += 1

        after_last_hadeeth_plain = ""
        h_pairs = HADEETH_PAIR_RE.findall(body_html)
        if h_pairs:
            hadiths_with_hadeeth_tag += 1
            seen_hids = list(dict.fromkeys(hid for hid, _ in h_pairs))
            h.hadeeth_tag_ids = seen_hids
            for hid in seen_hids:
                hadeeth_id_to_nums[hid].append(h.num_raw)
            if len(seen_hids) > 1:
                hadiths_with_multi_hadeeth_tags += 1
            h.hadeeth_tag_matn = re.sub(
                r"\s+", " ", " ".join(strip_html(seg, expand_ligatures=True) for _, seg in h_pairs)
            ).strip()

            first_h_pos = HADEETH_OPEN_RE.search(body_html).start()
            before_h = body_html[:first_h_pos]
            after_h = body_html[first_h_pos:]
            h.man_links_before_matn = [(mid, strip_html(mtxt)) for mid, mtxt in MAN_LINK_RE.findall(before_h)]
            h.man_links_inside_matn = [(mid, strip_html(mtxt)) for mid, mtxt in MAN_LINK_RE.findall(after_h)]
            if h.man_links_inside_matn:
                man_links_inside_matn_count += 1

            # Inspect trailing text AFTER the final </?hadeeth> close tag (excluding bare basmalah of next Kitab)
            close_matches = list(HADEETH_CLOSE_ANY_RE.finditer(body_html))
            if close_matches:
                tail_after = strip_html(body_html[close_matches[-1].end() :], expand_ligatures=True)
                tail_after_clean = tail_after.strip(" .،؛:«»\"()[]-")
                norm_tail = normalize_ar(tail_after_clean)
                if len(norm_tail.split()) >= 3 and norm_tail != "بسم الله الرحمن الرحيم":
                    after_last_hadeeth_plain = tail_after_clean
                    after_hadeeth_tail_hadiths.append((h, tail_after_clean))
        else:
            hadiths_without_hadeeth_tag.append(h)

        norm_plain = normalize_ar(h.plain_expanded)
        unvoc_with_punct = strip_diacritics(h.plain_expanded).translate(ARABIC_CHAR_MAP)
        is_tahwil = bool(TAHWIL_RE.search(norm_plain))
        if is_tahwil:
            tahwil_hadiths.append(h)
        m_mut = TRAILING_MUTABAAH_RE.search(unvoc_with_punct)
        if m_mut:
            # Slice on unvoc_with_punct itself so character offsets align accurately with the cue
            snippet_mut = unvoc_with_punct[m_mut.start() :].lstrip(" \n.:،؛»\"")
            trailing_mutabaah_hadiths.append((h, snippet_mut))
        # Genuine short no-Matn reference entries (e.g. "عن الأعمش... نحوه." or "بمثله" with no full Matn)
        matn_word_cnt = len(normalize_ar(h.hadeeth_tag_matn).split()) if h.hadeeth_tag_matn else 0
        if SHORT_NO_MATN_REF_RE.search(norm_plain) and (
            (not h.hadeeth_tag_ids and len(norm_plain.split()) <= 40)
            or (h.hadeeth_tag_ids and matn_word_cnt <= 8)
        ):
            short_ref_only_hadiths.append(h)
        if QUDSI_RE.search(norm_plain):
            qudsi_hadiths.append(h)
        if not h.hadeeth_tag_ids and "رسول الله" not in norm_plain and "النبي" not in norm_plain:
            numbered_mawquf_candidates.append(h)

        # --- Axis 7 Mode A: Current extract_sahabi_and_matn as-is ---
        sah_a, matn_a = extract_sahabi_and_matn(h.plain_text)
        entered_failsafe = matn_a.strip() == h.plain_text.strip()
        if sah_a and not entered_failsafe:
            norm_sah = normalize_ar(sah_a)
            if any(v in norm_sah for v in ("حدثنا", "اخبرنا", "سمعت", "انبانا")) or len(sah_a) > 45:
                bench_a["suspect_sahabi"] += 1
                if len(bench_a_failures) < 15:
                    bench_a_failures.append((h.num_raw, "suspect_sahabi_noise", sah_a, truncate(h.plain_text, 165)))
            else:
                bench_a["ok_sahabi_and_stripped"] += 1
        elif not sah_a and not entered_failsafe:
            bench_a["stripped_but_empty_sahabi"] += 1
            if len(bench_a_failures) < 15:
                bench_a_failures.append((h.num_raw, "empty_sahabi_anchor_only", "", truncate(h.plain_text, 165)))
        else:
            bench_a["failsafe_unstripped"] += 1
            if len(bench_a_failures) < 15:
                bench_a_failures.append((h.num_raw, "failsafe_unstripped", sah_a, truncate(h.plain_text, 165)))

        if is_tahwil:
            if sah_a and not entered_failsafe and "حدثنا" not in normalize_ar(matn_a[:60]):
                bench_a_tahwil_ok += 1
            else:
                bench_a_tahwil_fail += 1

        # --- Axis 7 Mode B: Tag-assisted (<hadeeth-N> + inr://man) + Ligature-expanded ---
        sah_b = ""
        matn_b = ""
        if h.hadeeth_tag_matn and len(normalize_ar(h.hadeeth_tag_matn).split()) >= 3:
            matn_b = h.hadeeth_tag_matn
            if h.man_links_before_matn:
                sah_b = h.man_links_before_matn[-1][1].strip(" ،,:؛.-")
            else:
                sah_b, _ = extract_sahabi_and_matn(h.plain_expanded)
            if sah_b:
                bench_b["tag_ok_sahabi_and_matn"] += 1
            else:
                bench_b["tag_matn_ok_empty_sahabi"] += 1
                if len(bench_b_empty_sahabi_samples) < 5:
                    bench_b_empty_sahabi_samples.append(
                        (h.num_raw, truncate(h.plain_expanded, 155), truncate(matn_b, 90))
                    )
        else:
            sah_b, matn_b = extract_sahabi_and_matn(h.plain_expanded)
            if sah_b and matn_b.strip() != h.plain_expanded.strip():
                bench_b["fallback_expanded_ok"] += 1
            elif matn_b.strip() != h.plain_expanded.strip():
                bench_b["fallback_stripped_empty_sahabi"] += 1
            else:
                bench_b["fallback_failsafe"] += 1

        if is_tahwil:
            if sah_b and matn_b and "حدثنا" not in normalize_ar(matn_b[:60]):
                bench_b_tahwil_ok += 1
            else:
                bench_b_tahwil_fail += 1

        best_matn = matn_b if matn_b else h.plain_expanded
        m_clean = normalize_ar(best_matn)
        m_hash = compute_matn_hash(m_clean)
        clean_matns_for_dedupe.append((h.num_raw, m_clean, m_hash, h.hadeeth_tag_ids))

    # =========================================================================
    # AXIS 3 Numbering Audit (exact accounting for all 7,563 numbers)
    # =========================================================================
    meta_numbers = indexes.get("numbers") or {}
    meta_num_max = indexes.get("number_max")
    seen_num_counter = Counter(all_seen_nums)
    dup_nums = sorted((n, c) for n, c in seen_num_counter.items() if c > 1)
    marginal_m_base_nums = {n for h in marginal_m_hadiths for n in h.num_ints}
    dup_from_marginal_m = [n for n, _ in dup_nums if n in marginal_m_base_nums]
    dup_non_marginal = [(n, c) for n, c in dup_nums if n not in marginal_m_base_nums]
    expected_set = set(range(1, 7564))
    seen_set = set(all_seen_nums)
    missing_nums = sorted(expected_set - seen_set)

    # Check where the few remaining missing numbers live in meta.indexes.numbers
    missing_samples: list[tuple[int, int, str]] = []
    for mn in missing_nums[:6]:
        pg1 = meta_numbers.get(str(mn))
        if isinstance(pg1, int) and 1 <= pg1 <= len(pages):
            missing_samples.append((mn, pg1 - 1, truncate(strip_html(pages[pg1 - 1]["text"]), 160)))

    shared_hadeeth_ids = {hid: nums for hid, nums in hadeeth_id_to_nums.items() if len(nums) > 1}
    top_hadeeth_groups = sorted(shared_hadeeth_ids.items(), key=lambda kv: len(kv[1]), reverse=True)[:8]

    # =========================================================================
    # AXIS 8: Internal Duplication Preview
    # =========================================================================
    t_dedupe0 = time.perf_counter()
    hash_buckets: dict[str, list[int]] = defaultdict(list)
    for i, (_, m_clean, m_hash, _) in enumerate(clean_matns_for_dedupe):
        if len(m_clean.split()) >= 4:
            hash_buckets[m_hash].append(i)

    exact_dup_groups = [idxs for idxs in hash_buckets.values() if len(idxs) > 1]
    exact_dup_hadiths_collapsed = sum(len(g) - 1 for g in exact_dup_groups)
    top_exact_groups = sorted(exact_dup_groups, key=len, reverse=True)[:5]

    doc_tokens: list[set[str]] = []
    shingle_postings: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for i, (_, m_clean, _, _) in enumerate(clean_matns_for_dedupe):
        toks = [w for w in m_clean.split() if len(w) > 1 and w not in STOPWORDS]
        doc_tokens.append(set(toks))
        if len(toks) >= 3:
            seen_sh = set()
            for j in range(len(toks) - 2):
                sh = (toks[j], toks[j + 1], toks[j + 2])
                if sh not in seen_sh:
                    seen_sh.add(sh)
                    shingle_postings[sh].append(i)

    pair_overlap: Counter[tuple[int, int]] = Counter()
    for sh, plist in shingle_postings.items():
        if 2 <= len(plist) <= 200:
            for a_i in range(len(plist)):
                u = plist[a_i]
                for b_i in range(a_i + 1, len(plist)):
                    pair_overlap[(u, plist[b_i])] += 1

    parent = list(range(len(clean_matns_for_dedupe)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for grp in exact_dup_groups:
        for other in grp[1:]:
            union(grp[0], other)

    shingle_merged_pairs = 0
    for (u, v), ov in pair_overlap.items():
        tu, tv = doc_tokens[u], doc_tokens[v]
        if not tu or not tv:
            continue
        min_len = min(len(tu), len(tv))
        if ov < 2 and min_len >= 10:
            continue
        inter = len(tu & tv)
        containment = inter / min_len
        jaccard = inter / len(tu | tv)
        if (containment >= 0.78 and inter >= 4) or (jaccard >= 0.65 and inter >= 4):
            union(u, v)
            shingle_merged_pairs += 1

    shingle_clusters: dict[int, list[int]] = defaultdict(list)
    for i in range(len(clean_matns_for_dedupe)):
        shingle_clusters[find(i)].append(i)

    multi_clusters = [c for c in shingle_clusters.values() if len(c) > 1]
    shingle_collapsed = sum(len(c) - 1 for c in multi_clusters)
    top_shingle_clusters = sorted(multi_clusters, key=len, reverse=True)[:5]
    dedupe_sec = time.perf_counter() - t_dedupe0

    hadeeth_id_pairs_total = 0
    hadeeth_id_pairs_in_same_cluster = 0
    for hid, _ in shared_hadeeth_ids.items():
        idxs = [i for i, item in enumerate(clean_matns_for_dedupe) if hid in item[3]]
        if len(idxs) >= 2:
            r0 = find(idxs[0])
            for k in idxs[1:]:
                hadeeth_id_pairs_total += 1
                if find(k) == r0:
                    hadeeth_id_pairs_in_same_cluster += 1

    # =========================================================================
    # Build Markdown Report
    # =========================================================================
    total_sec = time.perf_counter() - t0
    n_hadiths = len(hadiths)
    tarjamah_cat_counts = Counter(c for tb in tarajim_blocks for c in tb.categories)
    ok_a = bench_a["ok_sahabi_and_stripped"]
    ok_b = bench_b["tag_ok_sahabi_and_matn"] + bench_b["fallback_expanded_ok"]

    lines: list[str] = []
    w = lines.append

    w("# التقرير الهندسي والعلمي الشامل لكتاب «صحيح البخاري» (`1681` — ط السلطانية / زهير الناصر)")
    w("")
    w(f"> **الملفات المفحوصة:** `data/raw/1681.json` (`11,208` صفحة) و`data/raw/1681.meta.json` | **زمن الفحص الكامل:** `{total_sec:.2f}` ثانية  ")
    w("> **الغرض:** توفير تشخيص هندسي وعلمي دقيق للحالات الحدية (`Edge Cases`) لتغذية تنفيذ المرحلتين 2 (`parse_and_clean.py` + `common_arabic.py`) و3 (`deduplicate_and_build_db.py`).")
    w("")
    w("---")
    w("")

    # --- SECTION 1 ---
    w("## المحور 1: بنية الملف والفهارس (`Structure & Metadata Mapping`)")
    w("")
    w("### أ. مفاتيح الملفات الخام وحدود المقدمة")
    w(f"- **مفاتيح `1681.json`:** `{book_top_keys}`")
    w(f"- **مفاتيح `1681.meta.json -> meta`:** `{meta_keys}`")
    w(f"- **مفاتيح `1681.meta.json -> indexes`:** `{index_keys}` *(جميع فهارس الأبواب والأحاديث والأجزاء توجد في `.meta.json` وليس داخل `.json`)*.")
    w(f"- **هيكل عناصر `pages`:** `{dict(page_key_combos)}` | صفحات `page=None`: `{none_page_count}`")
    w("- **أين تنتهي المقدمة ويبدأ الكتاب الفعلي؟**")
    w(f"  - `meta.author_page_start`: `{author_page_start}` | `indexes.non_author`: `{non_author}`")
    w(f"  - الصفحات `idx=0..7` (جـ `المقدمة` وبداية `جـ 1` ص `1..5`): تحتوي على تقرير الشيخ حسونة النواوي ومقدمة مصححي الطبعة السلطانية.")
    w(f"  - **بداية «بدء الوحي»:** `idx={first_kitab_idx}` (`page=9` في `indexes.headings`، جـ `{pages[first_kitab_idx].get('vol')}` ص `{pages[first_kitab_idx].get('page')}`) تبدأ بـ `﷽ قَالَ الشَّيْخُ الإِمَامُ...`.")
    w(f"  - **بداية الحديث رقم `1` (إنما الأعمال بالنيات):** `idx={first_hadith_idx}` (جـ `{pages[first_hadith_idx].get('vol')}` ص `{pages[first_hadith_idx].get('page')}`).")
    w("")
    w("### ب. توزيع الأجزاء (`vol`) والصفحات المطبوعة")
    w("| الجزء (`vol`) | عدد صفحات Turath | أول `idx` | آخر `idx` | أول ص مطبوعة | آخر ص مطبوعة |")
    w("|---|---:|---:|---:|---:|---:|")
    for v, st in vol_stats.items():
        w(f"| `{v}` | {st['count']:,} | {st['first_idx']} | {st['last_idx']} | {st['min_pg']} | {st['max_pg']} |")
    w("")
    w("### ج. شجرة العناوين (`indexes.headings`) مقابل وسوم `<span data-type=\"title\">`")
    w(f"- **إجمالي العناوين في `indexes.headings`:** **`{len(headings):,}`** (المستويات: `{dict(sorted(heading_levels.items()))}`) — منها `{len(bare_bab_headings)}` عنواناً نصها «باب» فقط، و`{len(empty_title_headings)}` فارغة.")
    w(f"- **وسوم `<span data-type=\"title\">` داخل `pages`:** `{span_titles_total:,}` فقط (`{span_with_id:,}` بـ `id`، `{span_with_level:,}` بـ `data-level`، `{span_without_level:,}` بدون `data-level`، و`{bare_bab_spans}` نصها «باب» فقط) + **`{link_anchor_spans}`** وسم ربط فارغ `<span id=\"link-N\"> </span>`.")
    w(f"- **النتيجة الهندسية الحاسمة:** عدد عناوين `meta.indexes.headings` (`{len(headings):,}`) أكبر من وسوم `<span data-type=\"title\">` (`{span_titles_total:,}`) بـ `{len(headings) - span_titles_total:,}` عنواناً (لأن كثيراً من عناوين الكتب والأبواب وُضع لها `<span id=\"link-N\"> </span>` بدلاً من `data-type=\"title\"`). لذلك يجب اعتماد **`meta.indexes.headings`** مصدراً أساسياً لبناء مكدس `chapter_ar` (`level 1 > level 2 > level 3`) وتحديثه عند `page == idx + 1`، مع استخدام `<span data-type=\"title\">` كفاصل هيكلي لإغلاق الحديث المفتوح.")
    w("")
    w("**أمثلة حقيقية من `indexes.headings`:**")
    for h_ex in headings[2:7]:
        w(f"- `level={h_ex.get('level')}` | `page={h_ex.get('page')}` | `{h_ex.get('title')}`")
    if bare_bab_headings:
        w(f"- *(باب بلا ترجمة)* `level={bare_bab_headings[0].get('level')}` | `page={bare_bab_headings[0].get('page')}` | `{bare_bab_headings[0].get('title')}`")
    w("")
    w("---")
    w("")

    # --- SECTION 2 ---
    w("## المحور 2: تحليل وسوم HTML والكيانات والرموز الإسلامية (`HTML Tags, Entities & Ligatures`)")
    w("")
    w("### أ. جرد شامل لوسوم HTML في كامل الكتاب")
    w("| الوسم | عدد مرات الورود |")
    w("|---|---:|")
    for tg, cnt in tag_counter.most_common():
        w(f"| `{tg}` | {cnt:,} |")
    w("")
    w("**أنماط السمات للوسوم المفتوحة:**")
    for pat, cnt in tag_attr_patterns.most_common(12):
        w(f"- `{pat}`: `{cnt:,}`")
    w("")
    w("### ب. وسوم الرواة `<a href=\"inr://man-XXXX\">` ووسوم المتن `<hadeeth-XXXX>`")
    w(f"- **وسوم الرواة `<a href=\"inr://man-XXXX\">`:** `{total_man_links:,}` وسماً تغطي `{len(man_ids_distinct):,}` راوياً مميزاً وتوجد في `{hadiths_with_man_links:,}` حديثاً (`{hadiths_with_man_links * 100 / max(1, n_hadiths):.2f}%`).")
    w(f"  - **تحذير مهم:** ظهر وسم `<a href=\"inr://man-...\">` **بعد بداية `<hadeeth-N>`** (داخل المتن أو في المتابعات المذيّلة) في **`{man_links_inside_matn_count:,}`** حديثاً! لذلك القاعدة الدقيقة لاستخراج الصحابي هي: **أخذ آخر `<a href=\"inr://man-...\">` يقع قبل أول `<hadeeth-N>` حصراً**.")
    w(f"- **وسوم المتن `<hadeeth-XXXX>`:**")
    w(f"  - المفتوحة: **`{total_hadeeth_opens:,}`** | المغلقة بدون شرطة `<hadeeth>`: **`{hadeeth_close_noslash:,}`** | المغلقة بشرطة `</hadeeth>`: **`{hadeeth_close_slash:,}`** *(ملاحظة حرجة: الإغلاق دائماً `<hadeeth>` بلا شرطة `/`!)*.")
    w(f"  - تغطي **`{hadiths_with_hadeeth_tag:,}`** حديثاً مرقماً من أصل `{n_hadiths:,}` (**`{hadiths_with_hadeeth_tag * 100 / max(1, n_hadiths):.2f}%`**)، بينما تخلو منها **`{len(hadiths_without_hadeeth_tag)}`** حديثاً فقط (`{len(hadiths_without_hadeeth_tag) * 100 / max(1, n_hadiths):.2f}%`).")
    w(f"  - عدد المعرفات الفريدة داخل `<hadeeth-XXXX>`: **`{len(distinct_hadeeth_ids):,}`** معرفاً فقط (وهي معرّفات أطراف/مجموعات متن مشتركة عبر مكررات البخاري!).")
    w(f"  - أحاديث تحوي أكثر من معرّف `<hadeeth-N>` مختلف داخل نفس الرقم: `{hadiths_with_multi_hadeeth_tags}`.")
    w("")
    w("**عينات أحاديث مرقّمة تخلو من `<hadeeth-N>`:**")
    for ex in hadiths_without_hadeeth_tag[:5]:
        w(f"- **حديث `{ex.num_raw}`** (جـ `{ex.vol}` ص `{ex.print_page}`): `{truncate(ex.plain_expanded, 185)}`")
    w("")
    w("### ج. الكيانات (`HTML Entities`) ورموز اليونيكود الإسلامية (`Ligatures`)")
    w(f"- **الكيانات المكتشفة:** `{dict(entity_counter.most_common(12))}`")
    w(f"- **رموز يونيكود إسلامية إضافية:** `{dict(non_ascii_special_counter.most_common(10))}`")
    w("")
    w("| الرمز | الكود | المعنى المكافئ | عدد مرات الورود |")
    w("|---|---|---|---:|")
    for ch, (sym, desc) in LIGATURE_CATALOG.items():
        cnt = ligature_counter.get(ch, 0)
        if cnt:
            w(f"| `{sym}` | `U+{ord(ch):04X}` | {desc} | {cnt:,} |")
    w("")
    taraddi_lig_total = sum(
        ligature_counter.get(ch, 0) for ch in ("\ufd41", "\ufd42", "\ufd43", "\ufd44", "\ufd45")
    )
    w(f"> **أثرها الحرج على `common_arabic.py` الحالية:** `TARADDI_RE` الحالية تبحث عن النص المفكوك `رضي الله عنه` فقط، فتُخطئ في **`{taraddi_lig_total:,}` موضعاً** للرموز المركبة (`﵁`, `﵂`, `﵄`, `﵃`)! كما تبقى `&quot;` و`⦗رقم⦘` داخل المتن إن لم يُضَف `html.unescape` وحذف `⦗...⦘` وفك رموز اليونيكود قبل التطبيع.")
    w("")
    w("---")
    w("")

    # --- SECTION 3 ---
    w("## المحور 3: ترقيم الأحاديث وتقطيع الصفحات (`Hadith Numbering & Multi-Page Continuation`)")
    w("")
    w(f"- **الأرقام في `meta.indexes.numbers`:** `{len(meta_numbers):,}` (`number_max = {meta_num_max}`).")
    w(f"- **السجلات المرقمة المستخرجة من `pages`:** **`{n_hadiths:,}`** سجلاً مستقلاً (تشمل `{len(marginal_m_hadiths)}` حديثاً موسومةً بـ `(م)` مثل `393 (م) -` و`511 (م) -`، و`{len(compound_nums)}` رقماً مركّباً مثل `123 - 124`).")
    w(f"- **الترقيم الفرعي المدمج داخل المتن (`Inline Sub-Numbering`):** وُجدت **`{len(inline_subnum_hadiths)}`** حالةً يدمج فيها ترقيم فؤاد عبد الباقي رقمين أو ثلاثة وسط نفس الحديث (مثل حديث `299` الذي يرد داخله `٣٠٠ - وَكَانَ يَأْمُرُنِي...` و`٣٠١ - ...` في نفس السند والمتن!).")
    w(f"- **إجمالي الأرقام الفردية المغطاة من `1..7563`:** **`{len(seen_set):,}` / `7,563`** (`{len(seen_set) * 100 / 7563:.2f}%`) | أرقام مكررة: `{len(dup_nums)}` (منها **`{len(dup_from_marginal_m)}`** ناتجة عن اشتراك السجل الهامشي `(م)` في الرقم مع السجل الأصلي مثل `393` و`393 (م)`، و`{len(dup_non_marginal)}` تكراراً غير `(م)`: `{dup_non_marginal[:8]}`) | أرقام متبقية غير ملتقطة: `{len(missing_nums)}` ← `{missing_nums[:20]}`")
    if missing_samples:
        w("**عينات من الأرقام المتبقية القليلة في `meta.indexes.numbers` (أغلبها آثار/معلقات غير مرقّمة ببداية سطر):**")
        for mn, pidx, snip in missing_samples[:4]:
            w(f"- رقم `{mn}` (`idx={pidx}`): `{snip}`")
    w("**عينات أرقام مركّبة / فرعية مدمجة / هامشية `(م)`:**")
    for c_num, c_idx, c_snip in compound_nums[:3]:
        w(f"- *(مركّب)* رقم `{c_num}` (`idx={c_idx}`): `{c_snip}`")
    for in_num, subs, in_snip in inline_subnum_hadiths[:3]:
        w(f"- *(فرعي مدمج)* رقم `{in_num}` يحوي داخله `{subs}`: `{in_snip}`")
    for ex in marginal_m_hadiths[:2]:
        w(f"- *(موسوم بـ `(م)`)* رقم `{ex.num_raw}` (`idx={ex.start_page_idx}`): `{truncate(ex.plain_expanded, 150)}`")
    w("")
    w("### توزيع الأحاديث على الصفحات والأحاديث الممتدة")
    w(f"- **توزيع عدد الأحاديث التي تبدأ في كل صفحة:** `{dict(sorted(pages_hadith_counts.items()))}` *(ملاحظة مهمة: منصة تراث فصّلت معظم أحاديث البخاري في صفحات منفصلة بـ `11,208` صفحة؛ لذا نادراً ما تبدأ عدة أحاديث في صفحة واحدة: `{sum(v for k, v in pages_hadith_counts.items() if k >= 2)}` صفحات فقط!)*.")
    w(f"- **امتداد الحديث عبر الصفحات (`span`):** `{dict(sorted(span_pages_hist.items()))}` — أحاديث تمتد على `>= 2` صفحة: **`{sum(v for k, v in span_pages_hist.items() if k >= 2):,}`** حديثاً.")
    longest_span_hadiths.sort(reverse=True)
    w("- **أطول 5 أحاديث امتداداً في الصفحات:**")
    for sp, hn, ch in longest_span_hadiths[:5]:
        w(f"  - حديث `{hn}`: يمتد على **`{sp}`** صفحات (`{ch}`)")
    w("- **قاعدة الدمج الحاسمة دون اختلاط بالباب التالي:** يغلق السجل المفتوح فوراً عند: (1) `<span data-type=\"title\">`، أو (2) ظهور عنوان جديد في `meta.indexes.headings` لتلك الصفحة، أو (3) رقم حديث جديد متسلسل (بما في ذلك الصيغ `<hadeeth-N>NUM -` و`NUM (م) -`).")
    w("")
    w("---")
    w("")

    # --- SECTION 4 ---
    w("## المحور 4: تراجم الأبواب، المعلقات، والآثار الموقوفة والمقطوعة (`Tarajim, Mu'allaqat & Athar`)")
    w("")
    w(f"- **إجمالي كتل النصوص غير المرقمة في تراجم الأبواب:** `{len(tarajim_blocks):,}` كتلة.")
    w("- **التصنيف البرمجي للكتل:**")
    for cat, cnt in tarjamah_cat_counts.most_common():
        w(f"  - `{cat}`: `{cnt:,}` كتلة")
    w(f"- **الأحاديث القدسية المرشحة (`qudsi`) بين المرقّمة:** `{len(qudsi_hadiths):,}` حديثاً.")
    w(f"- **السجلات المرقّمة الخالية من `<hadeeth-N>` ومن ذكر النبي ﷺ (مرشحة موقوفة/أثر):** `{len(numbered_mawquf_candidates)}` سجلاً.")
    w("")
    w("### عينات حقيقية من تراجم الأبواب:")
    for target_cat, label in [
        ("muallaq_marfu", "معلّق مرفوع في ترجمة باب"),
        ("mawquf_candidate", "أثر موقوف على صحابي في ترجمة باب"),
        ("maqtu_candidate", "أثر مقطوع على تابعي/إمام في ترجمة باب"),
        ("quran_verse", "آية قرآنية في ترجمة باب"),
    ]:
        matches = [tb for tb in tarajim_blocks if target_cat in tb.categories]
        w(f"**{label} (إجمالي `{len(matches):,}`):**")
        for ex in matches[:3]:
            w(f"- (جـ `{ex.vol}` ص `{ex.print_page}` — `{truncate(ex.chapter_ar, 65)}`): `{truncate(ex.plain_text, 185)}`")
    w("")
    w("### القاعدة البرمجية للتمييز في صحيح البخاري:")
    w("1. **`marfu` / `qudsi`:** أي حديث مرقّم يحوي `<hadeeth-N>` أو صيغة رفع صريحة للنبي ﷺ (ويُوسم `qudsi` عند مطابقة `QUDSI_RE`).")
    w("2. **`muallaq`:** أي كتلة في ترجمة الباب تحوي `<hadeeth-N>` (مثل `بَابُ عَقْدِ الإِزَارِ... وَقَالَ أَبُو حَازِمٍ عَنْ سَهْلٍ <hadeeth-230>: «صَلَّوْا مَعَ النَّبِيِّ ﷺ...»`) أو صيغة رفع بدون إسناد متصل، أو تعليق مذيّل بعد إغلاق `<hadeeth>`.")
    w("3. **`mawquf` و`maqtu`:** في تراجم الأبواب (عند غياب الرفع للنبي ﷺ): يُوسم قول الصحابي (برموز الترضي `﵁/﵂/﵄` أو قائمة الصحابة) كـ `mawquf`، ويُوسم قول التابعي/الإمام (`الحسن، مجاهد، عطاء، إبراهيم، الزهري، قتادة، عمر بن عبد العزيز...`) كـ `maqtu` (يُحفظ نص الأثر والقائل والموضع بدون إسناد ولا يخرج إلا عند `--include-maqtu`).")
    w("")
    w("---")
    w("")

    # --- SECTION 5 ---
    w("## المحور 5: تحويل الإسناد (`ح`) والمتابعات المذيّلة (`Tahwil & Trailing Mutaba'at`)")
    w("")
    w(f"- **أحاديث تحويل الإسناد (`ح`):** **`{len(tahwil_hadiths)}`** حديثاً (`{len(tahwil_hadiths) * 100 / max(1, n_hadiths):.2f}%` — البخاري يقلل من رمز `ح` مقارنة بمسلم).")
    w(f"  - أداء الوضع A (الحالي) على أحاديث التحويل: نجاح `{bench_a_tahwil_ok}` | فشل `{bench_a_tahwil_fail}`.")
    w(f"  - أداء الوضع B (بالوسوم + فك اليونيكود) على أحاديث التحويل: نجاح **`{bench_b_tahwil_ok}`** | فشل **`{bench_b_tahwil_fail}`**.")
    w(f"- **أحاديث تحوي متابعات أو تعليقات مذيّلة (`تابعه / رواه / وقال الليث / قال أبو عبد الله...`):** **`{len(trailing_mutabaah_hadiths):,}`** حديثاً (وعبر الفحص الهيكلي لما بعد إغلاق آخر وسم `<hadeeth>` بعد استبعاد بسملة الكتاب التالي: وُجد نصّ ذيلي يبلغ `>= 3` كلمات في **`{len(after_hadeeth_tail_hadiths):,}`** حديثاً؛ مع ملاحظة أن بسملة بداية الكتاب الجديد `﷽` ترد أحياناً قبل `<span data-type=\"title\">` فيجب فصلها عن ذيل الحديث السابق!).")
    w(f"- **سجلات مرقّمة قصيرة تنتهي بإحالة بلا متن (`نحوه / بمثله / بهذا`):** **`{len(short_ref_only_hadiths)}`** حديثاً.")
    w("")
    w("**عينات أحاديث تحويل الإسناد (`ح`):**")
    for ex in tahwil_hadiths[:3]:
        w(f"- حديث `{ex.num_raw}` (جـ `{ex.vol}` ص `{ex.print_page}`): `{truncate(ex.plain_expanded, 195)}`")
    w("")
    w("**عينات المتابعات والتعليقات المذيّلة (`تابعه / رواه / قال أبو عبد الله...`):**")
    for ex, mut_snip in trailing_mutabaah_hadiths[:4]:
        w(f"- حديث `{ex.num_raw}` (جـ `{ex.vol}` ص `{ex.print_page}`): `... {truncate(mut_snip, 175)}`")
    w("")
    w("**عينات الإحالات القصيرة بلا متن (`نحوه / بمثله / بهذا`):**")
    for ex in short_ref_only_hadiths[:4]:
        w(f"- حديث `{ex.num_raw}` (جـ `{ex.vol}` ص `{ex.print_page}`): `{truncate(ex.plain_expanded, 195)}`")
    w("")
    w("- **القاعدة الهندسية:** استخراج المتن من `<hadeeth-N>...</hadeeth>` يعزل تلقائياً كل المتابعات المذيّلة الواقعة بعد إغلاق `<hadeeth>` حتى لا تشوّه `matn_hash`؛ كما أن أخذ آخر `<a href=\"inr://man-...\">` قبل `<hadeeth-N>` يتجاوز كل تحويلات `ح` ويلتقط الصحابي الأخير بدقة شبه 100%. أما السجلات المختصرة جداً (`نحوه/بمثله`) فتُدمج كموضع تخريج إضافي للحديث السابق لها في الباب.")
    w("")
    w("---")
    w("")

    # --- SECTION 6 ---
    w("## المحور 6: الحواشي السفلية وإحالات الأطراف (`Footnotes & Internal Cross-References`)")
    w("")
    w(f"- **صفحات تحتوي على خط فاصل (`_________` أو `<hr>`):** `{fn_sep_pages}` صفحة (منها `<hr>`: `{hr_pages}`) وتنقسم فعلياً إلى **نوعين مختلفين تماماً** (اكتشاف حرج!):")
    w(f"  1. **حواشي تحريرية من المكتبة الشاملة (`(^١) (تعليق الشاملة)` أو `(تعليق الشاملة) (^١)`):** **`{fn_editorial_pages}`** صفحة (تذكر فروق نسخ أبي ذر والأصيلي والكشميهني وفتح الباري) ← **يجب حذف ما تحت الخط فيها** حتى لا تتلوث متون البخاري بعبارة «تعليق الشاملة»!")
    w(f"  2. **أحاديث هامشية مرقّمة محصورة بين معقوفين `[...]` موضوعة تحت `_________`:** **`{fn_marginal_hadith_pages}`** صفحة (مثل حديث `173` في `idx=310`) ← **يجب الإبقاء عليها كأحاديث مرقّمة وعدم حذفها** (مع الانتباه لحذف أي `(تعليق الشاملة)` يليها بعد القوس `]`!).")
    w(f"  3. فواصل أخرى: `{fn_other_pages}` صفحة.")
    w(f"- **صفحات بأرقام حواشٍ `(...١)`:** `{paren_fn_pages}` | **علامات صفحات المطبوع المضمنة `⦗N⦘`:** `{print_page_markers_total:,}` موضعاً.")
    w(f"- **تكرار كلمات الإحالات:** `{dict(atraf_mentions)}` *(الخلاصة: نسخة `1681.json` خالية من هوامش `أطرافه:` التقليدية، لكنها تحتوي على كنز أدق منه وهو معرّف `<hadeeth-XXXX>`)*.")
    w("")
    w("**عينات حواشي الشاملة التحريرية (تُحذف من المتن):**")
    for pidx, v, pnum, snip in fn_editorial_samples[:3]:
        w(f"- `idx={pidx}` (جـ `{v}` ص `{pnum}`): `{snip}`")
    w("**عينات الأحاديث الهامشية الموضوعة تحت `_________` (تُحفظ كأحاديث):**")
    for pidx, v, pnum, snip in fn_marginal_samples[:3]:
        w(f"- `idx={pidx}` (جـ `{v}` ص `{pnum}`): `{snip}`")
    if fn_other_samples:
        w(f"**عينات الفواصل الأخرى (`{fn_other_pages}` صفحة) لمعرفة طبيعتها بدقة:**")
        for pidx, v, pnum, snip in fn_other_samples[:4]:
            w(f"- `idx={pidx}` (جـ `{v}` ص `{pnum}`): `{snip}`")
    w("")
    w(f"- **كنز `<hadeeth-XXXX>` بديلاً عن «أطرافه»:** `{len(shared_hadeeth_ids):,}` معرّف أطراف مشترك داخل البخاري؛ أكبر 5 مجموعات:")
    for hid, nums in top_hadeeth_groups[:5]:
        w(f"  - `<hadeeth-{hid}>`: تكرر **`{len(nums)}`** مرة في الأحاديث: `{nums[:10]}`")
    w("")
    w("---")
    w("")

    # --- SECTION 7 ---
    w("## المحور 7: اختبار عملي لدالة `extract_sahabi_and_matn` الحالية (`Dry-Run Benchmark`)")
    w("")
    w("| المقياس | الوضع A: الدالة الحالية (`common_arabic.py` كما هي) | الوضع B: المطوّر (`<hadeeth>` + `inr://man` + فك اليونيكود) |")
    w("|---|---:|---:|")
    w(f"| **نجاح كامل (استخراج الصحابي + حذف الإسناد)** | **{ok_a:,}** ({ok_a * 100 / max(1, n_hadiths):.2f}%) | **{ok_b:,}** ({ok_b * 100 / max(1, n_hadiths):.2f}%) |")
    w(f"| **حذف السند ولكن `sahabi_name` فارغ** | {bench_a['stripped_but_empty_sahabi']:,} ({bench_a['stripped_but_empty_sahabi'] * 100 / max(1, n_hadiths):.2f}%) | {bench_b['tag_matn_ok_empty_sahabi'] + bench_b['fallback_stripped_empty_sahabi']:,} ({(bench_b['tag_matn_ok_empty_sahabi'] + bench_b['fallback_stripped_empty_sahabi']) * 100 / max(1, n_hadiths):.2f}%) |")
    w(f"| **دخول `Fail-Safe` (بقي السند غير محذوف)** | {bench_a['failsafe_unstripped']:,} ({bench_a['failsafe_unstripped'] * 100 / max(1, n_hadiths):.2f}%) | {bench_b['fallback_failsafe']:,} ({bench_b['fallback_failsafe'] * 100 / max(1, n_hadiths):.2f}%) |")
    w(f"| **اسم صحابي مشكوك فيه (ضجيج/طول زائد)** | {bench_a['suspect_sahabi']:,} ({bench_a['suspect_sahabi'] * 100 / max(1, n_hadiths):.2f}%) | — |")
    w("")
    w("### 10 عينات حقيقية من إخفاقات الدالة الحالية (الوضع A):")
    for i_f, (fnum, freason, fsah, fsnip) in enumerate(bench_a_failures[:10], 1):
        w(f"{i_f}. **حديث `{fnum}`** — السبب: `{freason}` | `sahabi_a=\"{fsah}\"`  ")
        w(f"   النص: `{fsnip}`")
    w("")
    if bench_b_empty_sahabi_samples:
        w("### عينات من حالات الوضع B التي استُخرج متنها بدقة وبقي `sahabi_name` فارغاً:")
        b_empty_sah_cnt = bench_b["tag_matn_ok_empty_sahabi"] + bench_b["fallback_stripped_empty_sahabi"]
        w(f"*(توضح هذه العينات أن معظم الـ `{b_empty_sah_cnt}` حالة هي أحاديث معطوفة على السابق مثل `وَبِإِسْنَادِهِ` أو `وَقَالَتْ:`، أو معلّقات قصيرة بغير رابط `inr://man` قبل `<hadeeth-N>` — ويمكن وراثة اسم الصحابي فيها تلقائياً من الحديث السابق في الباب!)*")
        for bnum, bfull, bmatn in bench_b_empty_sahabi_samples[:4]:
            w(f"- **حديث `{bnum}`** — النص: `{bfull}` | المتن المستخرج: `{bmatn}`")
        w("")
    b_clean_matn_total = ok_b + bench_b["tag_matn_ok_empty_sahabi"] + bench_b["fallback_stripped_empty_sahabi"]
    w(
        f"**ملخص الفارق الكمي:** الاعتماد على `common_arabic.py` الحالية وحدها دون فك رموز اليونيكود ودون استثمار وسوم `<hadeeth-N>` و`inr://man` يحقق **`{ok_a * 100 / max(1, n_hadiths):.2f}%`** فقط؛ بينما الوضع B المطوّر يقفز بنجاح **(الصحابي + المتن معاً)** إلى **`{ok_b * 100 / max(1, n_hadiths):.2f}%`** (`{ok_b:,}` حديثاً)، ويصل عزل المتن الصافي فيه إلى **`{b_clean_matn_total * 100 / max(1, n_hadiths):.2f}%`** (`{b_clean_matn_total:,}` حديثاً)!"
    )
    w("")
    w("---")
    w("")

    # --- SECTION 8 ---
    w("## المحور 8: معاينة التكرار الداخلي في البخاري (`Internal Duplication Preview for Phase 3`)")
    w("")
    w(f"- **إجمالي السجلات المفحوصة:** `{n_hadiths:,}` | **زمن حساب التجميع الداخلي:** `{dedupe_sec:.2f}` ثانية.")
    w(f"- **التطابق الحرفي (`matn_hash`):**")
    w(f"  - البصمات الفريدة (لمتون `>= 4` كلمات): **`{len(hash_buckets):,}`** | مجموعات التطابق الحرفي (`>= 2`): **`{len(exact_dup_groups):,}`** (تطوي **`{exact_dup_hadiths_collapsed:,}`** تكراراً حرفياً).")
    w("- **أكبر 5 مجموعات تطابق حرفي:**")
    for grp in top_exact_groups:
        nums_g = [clean_matns_for_dedupe[i][0] for i in grp]
        w(f"  - `{len(grp)}` نسخ — الأحاديث `{nums_g[:8]}`: `{truncate(clean_matns_for_dedupe[grp[0]][1], 90)}`")
    w("")
    w(f"- **التشابه القريب عبر `3-Gram Shingles` + Union-Find:**")
    w(f"  - أزواج المرشحين المدموجة: `{shingle_merged_pairs:,}`")
    w(f"  - المجموعات الفريدة الناتجة داخل البخاري وحده: **`{len(shingle_clusters):,}`** (منها **`{len(multi_clusters):,}`** مجموعة مكررة تطوي **`{shingle_collapsed:,}`** حديثاً — أي تقليص بنسبة **`{shingle_collapsed * 100 / max(1, n_hadiths):.1f}%`** داخل البخاري وحده!).")
    w(f"  - **التحقق المتقاطع مع معرّفات `<hadeeth-XXXX>`:** من بين `{hadeeth_id_pairs_total:,}` زوجاً يجمعه نفس معرّف `<hadeeth-N>`، طابقته الـ Shingles في `{hadeeth_id_pairs_in_same_cluster:,}` زوجاً (`{hadeeth_id_pairs_in_same_cluster * 100 / max(1, hadeeth_id_pairs_total):.1f}%`)؛ والفارق ناتج عن تقطيع الإمام البخاري للحديث الطويل في عدة أبواب بألفاظ مختصرة — لذا فإن **الجمع بين `3-gram shingles` ومعرّف `<hadeeth-N>` كإشارة تحقق إضافية في المرحلة 3** يرفع دقة دمج أطراف البخاري واستخراج الزيادات إلى مستوى استثنائي!")
    w("- **أكبر 5 مجموعات متشابهة (`3-Gram Shingles`):**")
    for grp in top_shingle_clusters:
        nums_g = [clean_matns_for_dedupe[i][0] for i in grp]
        w(f"  - `{len(grp)}` روايات — الأحاديث `{nums_g[:10]}`: `{truncate(clean_matns_for_dedupe[grp[0]][1], 90)}`")
    w("")
    w("---")
    w("")

    # --- SECTION 9: ACTIONABLE RECOMMENDATIONS ---
    w("## القسم الختامي: التوصيات التنفيذية المباشرة للمرحلتين 2 و 3")
    w("")
    w("### 1. تعديلات إلزامية في `scripts/pipeline/common_arabic.py`")
    w("1. **تنظيف ما قبل التطبيع:** تطبيق `html.unescape()` وحذف `⦗[^⦘]+⦘` وحذف فواصل الأرقام الفرعية المدمجة `(?<=[،.\\s])[0-9٠-٩]+\\s*-\\s*` عند استخراج المتن الصافي.")
    w("2. **فك رموز اليونيكود الإسلامية (`LIGATURE_EXPANSION_MAP`):** فك `﵁/﵂/﵃/﵄/﵅/﵇/﵊/﵀/﵏/﷿/ﷺ/ﷻ/﷽` **قبل** تشغيل `TARADDI_RE` و`normalize_ar`. (هذا وحده يعالج آلاف الإخفاقات في كتب تراث كلها وليس البخاري وحده!).")
    w("3. **توسيع `ISNAD_PREFIX_RE`:** ليشمل `قال لي` و`وقال` و`وحدثني` و`وأخبرنا` و`عن` بعد أخذ آخر إسناد في أحاديث التحويل `ح`.")
    w("")
    w("### 2. قواعد محلّل صحيح البخاري (`1681`) في `scripts/pipeline/parse_and_clean.py`")
    w(f"1. **حدود البداية:** تجاهل المقدمة (`idx < {first_kitab_idx}`) والبدء من `idx={first_kitab_idx}` (`بدء الوحي`).")
    w(f"2. **مسار الباب (`chapter_ar`):** قراءته من `1681.meta.json -> indexes.headings` (`{len(headings):,}` عنواناً)، وليس من `<span data-type=\"title\">` وحدها (`{span_titles_total:,}`)، مع الحفاظ على `level 1` عند الأبواب الفارغة `باب`.")
    w(f"3. **التعامل الذكي مع فاصل `_________` (`{fn_sep_pages}` صفحة):**")
    w("   - إذا بدأ ما تحت الخط بـ `\\(\\^?[0-9٠-٩]+\\)` أو `\\(تعليق\\s+الشاملة\\)` ← يُفصل ويُحذف من المتن (وكذلك حذف أي ذيل `(تعليق الشاملة): ...` بعد إغلاق المعقوفين `]`).")
    w("   - إذا بدأ ما تحت الخط برقم حديث `[0-9٠-٩]+\\s*-\\s*\\[` أو باب هامشي `[بَابُ ... ١٧١٢ -` ← يُحفظ كحديث مرقّم معتمد.")
    w("4. **استغلال وسوم `<hadeeth-N>...</hadeeth>` (مغلق بلا شرطة `/`!):**")
    w("   - جمع مقاطع `HADEETH_PAIR_RE` كـ `matn_original` نظيف (يعزل تلقائياً المتابعات المذيّلة وبسملة الكتاب التالي `﷽` بعد الإغلاق).")
    w("   - أخذ **آخر `<a href=\"inr://man-...\">` يقع قبل أول `<hadeeth-N>`** كـ `sahabi_name` (لا تأخذ الروابط الواقعة داخل المتن أو بعده)، وفي حالات العطف (`وبإسناده` / `وقالت:` / `وعنه`) توريث `sahabi_name` من الحديث السابق في نفس الباب.")
    w("   - دعم الأرقام المسبوقة بوسم `<hadeeth-N>٣٥٢ -` والأرقام الهامشية `٣٩٣ (م) -` وتسجيل الأرقام الفرعية المدمجة داخل المتن (`٢٩٩` يشمل `٣٠٠، ٣٠١`) في نطاق رقم الحديث (`299-301`).")
    w("5. **تراجم الأبواب والآثار والإحالات القصيرة:**")
    w("   - فصل كتل تراجم الأبواب وتصنيفها (`muallaq` للمرفوع المعلّق، `mawquf` لقول الصحابي، `maqtu` لقول التابعي بدون إسناد).")
    w("   - السجلات المرقّمة القصيرة جداً المنتهية بـ `نحوه/بمثله/بهذا` تُدمج كموضع تخريج إضافي للحديث السابق لها.")
    w("")
    w("### 3. توصيات للمرحلة 3 (`scripts/pipeline/deduplicate_and_build_db.py`)")
    w(f"1. **الاستفادة من معرّف `<hadeeth-XXXX>` (`{len(distinct_hadeeth_ids):,}` مجموعة):** استخدامه كإشارة مساعدة للتحقق من تجميع أطراف البخاري وتكاملها مع `3-gram shingles` (خاصة عندما يختصر البخاري طرف حديث طويل في باب آخر).")
    w("2. **توحيد المكررات وحفظ الزيادات:** سيتقلص البخاري داخلياً من `~7,200+` سجل مرقّم (تغطي `7,563` رقماً) إلى نحو **`~3,500–5,100`** متن فريد (مع حفظ كافة الأرقام والصفحات في `takhrij_other_sources` وحفظ أي زيادة لفظية في `ziyadat_json`).")

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")

    summary = [
        f"=== BUKHARI 1681 DIAGNOSTIC SUMMARY ({total_sec:.2f}s) ===",
        f"Pages: {len(pages):,} | Kitab Bad' al-Wahy idx={first_kitab_idx} | Hadith #1 idx={first_hadith_idx}",
        f"Headings (meta): {len(headings):,} | Bare 'باب': {len(bare_bab_headings)} | Span titles: {span_titles_total:,} | Link anchors: {link_anchor_spans}",
        f"Man links: {total_man_links:,} ({len(man_ids_distinct):,} unique) | After <hadeeth-N>: {man_links_inside_matn_count:,}",
        f"<hadeeth-N>: {total_hadeeth_opens:,} opens | <hadeeth>={hadeeth_close_noslash:,} vs </hadeeth>={hadeeth_close_slash} | Unique IDs: {len(distinct_hadeeth_ids):,} (shared: {len(shared_hadeeth_ids):,})",
        f"Hadith records: {n_hadiths:,} (marginal (م)={len(marginal_m_hadiths)}, compound={len(compound_nums)}, w/inline subnums={len(inline_subnum_hadiths)})",
        f"Numbers covered (1..7563): {len(seen_set):,}/7563 ({len(seen_set)*100/7563:.2f}%) | Missing: {len(missing_nums)} | Dups: {len(dup_nums)}",
        f"With <hadeeth-N>: {hadiths_with_hadeeth_tag:,} ({hadiths_with_hadeeth_tag*100/max(1,n_hadiths):.2f}%) | Without: {len(hadiths_without_hadeeth_tag)}",
        f"Multi-hadith pages (>=2): {sum(v for k,v in pages_hadith_counts.items() if k>=2)} | Multi-page hadiths (>=2 pgs): {sum(v for k,v in span_pages_hist.items() if k>=2):,}",
        f"Tarajim blocks: {len(tarajim_blocks):,} | Qudsi: {len(qudsi_hadiths)} | Tahwil (ح): {len(tahwil_hadiths)} (A_ok={bench_a_tahwil_ok}, B_ok={bench_b_tahwil_ok}) | Mutaba'at regex={len(trailing_mutabaah_hadiths):,}, tail_after_hadeeth={len(after_hadeeth_tail_hadiths):,} | Short ref-only: {len(short_ref_only_hadiths)}",
        f"Footnotes sep pages: {fn_sep_pages} (Shamela editorial={fn_editorial_pages}, marginal hadiths={fn_marginal_hadith_pages}, other={fn_other_pages})",
        f"Ligatures: ﷺ={ligature_counter.get('\ufdfa',0):,}, ﵁={ligature_counter.get('\ufd41',0):,}, ﵂={ligature_counter.get('\ufd42',0):,}, ﵄={ligature_counter.get('\ufd44',0):,}, ⦗⦘={print_page_markers_total:,}",
        f"Benchmark Mode A (current): ok={ok_a:,} ({ok_a*100/max(1,n_hadiths):.1f}%) | empty_sahabi={bench_a['stripped_but_empty_sahabi']:,} | failsafe={bench_a['failsafe_unstripped']:,} | suspect={bench_a['suspect_sahabi']:,}",
        f"Benchmark Mode B (tags+ligatures): ok={ok_b:,} ({ok_b*100/max(1,n_hadiths):.1f}%) | empty_sahabi={bench_b['tag_matn_ok_empty_sahabi']+bench_b['fallback_stripped_empty_sahabi']:,} | failsafe={bench_b['fallback_failsafe']:,}",
        f"Dedupe preview ({dedupe_sec:.2f}s): exact_collapsed={exact_dup_hadiths_collapsed:,} | shingle_clusters={len(shingle_clusters):,} (collapsed={shingle_collapsed:,}, {shingle_collapsed*100/max(1,n_hadiths):.1f}%)",
        f"Report saved: {REPORT_PATH}",
    ]
    print("\n".join(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
