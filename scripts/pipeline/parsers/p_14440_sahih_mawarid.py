from __future__ import annotations

import html
import re
from typing import Any

from scripts.pipeline.base_parser import BaseBookParser, parse_arabic_int
from scripts.pipeline.book_gate_runner import register_parser
from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    DIACRITICS_RE,
    LIGATURE_RE,
    clean_raw_markup,
    expand_islamic_ligatures,
    normalize_ar,
    strip_diacritics,
)
from scripts.pipeline.common_models import GradeTier, NarrationType, RawExtractedItem

# ---------------------------------------------------------------------------
# 1. Edition Geometry & Structural Regexes (Sahih Mawarid 14440 — Al-Albani)
# ---------------------------------------------------------------------------

# Non-hadith front matter: Vol 1 p1..p90 (cover, publisher, Al-Albani intro, Haythami intro)
# and Vol 2 p532..p535 (Vol 2 cover & copyright pages).
SKIP_PAGES: frozenset[int] = frozenset(range(1, 91)) | frozenset({532, 533, 534, 535})

FN_SEP_RE = re.compile(r"\n?\s*_{5,}\s*\n?")
TITLE_SPAN_RE = re.compile(
    r'<span\s+data-type="title"(?:\s+id=toc-(\d+))?[^>]*>(.*?)</span>',
    re.DOTALL | re.IGNORECASE,
)
EMPTY_BAB_RE = re.compile(r"^\s*\[ليس\s+(?:تحته|فيه)[^\]]*\]\s*$")
STARS_SEP_RE = re.compile(r"^\s*\*\s*\*\s*\*\s*$")

# 4 unwrapped headings in p91..p1053 (p176, p711, p885, p1005)
UNWRAPPED_HEADING_RE = re.compile(
    r"^(?:\[?\s*(?:باب|كتاب|أبواب|سورة)\b|"
    r"[٠-٩0-9]{1,3}\s*(?:\([٠-٩0-9]+\)\s*)?[-–—]\s*(?:باب|كتاب|أبواب|سورة)\b)"
)

# Dual / Mustadrak hadith start line:
# Covers:
#   - N1 - N2 - <rest>
#   - N1 - [N2 - <rest>                     (Al-Albani Mustadrak from al-Ihsan)
#   - N1 - [N2 وN3 وN4 - <rest>             (#193)
#   - N1 - [N2 وN3] <rest>                  (#446)
#   - N1 - N2 - N3 - <rest>                 (Mawarid ranges e.g. ٦٤ - ٧٤ - ٧٦ -)
#   - N1 - N2 - وN3 - <rest>                (#2182)
#   - N1 - N2/ K - <rest>                   (#239, #240, #2129)
#   - N1 - N2 <rest>                        (#1754 missing second dash)
HADITH_DUAL_START_RE = re.compile(
    r"^([٠-٩0-9]{1,4})\s*[-–—]\s*"
    r"(\[)?\s*"
    r"([٠-٩0-9]{1,4}"
    r"(?:\s*(?:/\s*[٠-٩0-9]{1,2}|(?:[-–—]\s*و|،\s*و|و|،|[-–—]|إلى)\s*[٠-٩0-9]{1,4}))*)"
    r"\s*(\])?\s*(?:[-–—:\.]\s*)?(.*)$"
)

# 3 single-numbered hadiths (#798, #912, #920) — guarded by sequential proximity to prev_n1
HADITH_SINGLE_START_RE = re.compile(
    r"^([٠-٩0-9]{1,4})\s*[-–—]\s*"
    r"((?:و?عن|وفي\s+طريق|أنّ?|إنّ?)\b.*)$"
)

# 2 inline mid-line hadith starts (#447 on p257 and #2118 on p993)
HADITH_INLINE_START_RE = re.compile(
    r"^(.*?\S)\s+([٠-٩0-9]{1,4})\s*[-–—]\s*(\[)?\s*([٠-٩0-9]{1,4})\s*[-–—]\s*"
    r"((?:و?عن|أنّ?|وفي\s+طريق)\b.*)$"
)

# Footnote number extraction from page footnote block
FN_DEF_NUM_RE = re.compile(r"(?:^|\n|\.\s+|؛\s+|و)\(([٠-٩0-9]{1,2})\)")

# Quranic ﴿...﴾ protection across multi-line text (e.g. Surah Hud v.15 in #2119)
QURAN_SPAN_RE = re.compile(r"﴿[^﴾]*﴾", re.DOTALL)

# Inline verdict glued to end of last matn line (#2101 on p987)
INLINE_TRAILING_VERDICT_RE = re.compile(
    r"^(.*?[!.\?؟\"»])\s+((?:صحيح|حسن)(?:\s+(?:لغيره|صحيح))?\s*[-–—]\s*\"[^\"]+\"\s*\([^\)]+\)\.?)\s*$"
)

# Standalone Al-Albani verdict line detector
VERDICT_OPEN_UNVOC_RE = re.compile(
    r"^(?:صحيح|صحح|حسن|صحيح\s+لغيره|حسن\s+لغيره|حسن\s+صحيح|"
    r"صحيح\s+الاسناد|حسن\s+الاسناد|اسناده\s+(?:صحيح|حسن|جيد|قوي)|"
    r"ضعيف\s+جدا\.?$|منكر\s+بل\s+باطل|"
    r"انظر\s+ما\s+قبله\.?$|\"صحيح\s+ابي\s+داود\")"
)

VERDICT_REF_HINT_UNVOC_RE = re.compile(
    r"(?:لغيره|الاسناد|انظر|المصدر|نفس\s+المصدر|تقدم|سلف|مضي|دون\s+قوله|دون\s+جمله|دون\s+ذكر|"
    r"موقوف|مقطوع|مختصرا|مكرر|الصحيحه|الضعيفه|المشكاه|الارواء|التعليق|التعليقات|"
    r"الرغيب|الترغيب|الروض|ابي\s+داود|الترمذي|النسايي|ابن\s+ماجه|ابن\s+خزيمه|احمد|"
    r"الجنايز|صفه\s+الصلاه|ظلال\s+الجنه|الادب|الزفاف|المختاره|مختصر|كشف\s+الاستار|"
    r"فقه\s+السيره|تمام\s+المنه|غايه\s+المرام|تحذير\s+الساجد|اقتضاء\s+العلم|رفع\s+الاستار|"
    r"بلفظ|بما\s+قبله|بما\s+بعده|المرفوع|مرفوعا|شاذ|منكر|باطل|ضعي?ف)"
)

# Haythami / Al-Albani pure editorial lines inside body
HAYTHAMI_EDITORIAL_START_RE = re.compile(
    r"^(?:\(\s*قلت\s*\)\s*[:،\.]?|"
    r"قلت\s*[:،]\s*(?:تقدم|قد\s+تقدم|في\s+\"?الصحيح|هو\s+في|وهو\s+في|فذكر\s+الحديث|بل\s+هو|رواه|في\s+الأصح)|"
    r"وفي\s+الباب\s+حديث\s+آخر\s+عنه)"
)
# Lines where Al-Albani supplies the actual Matn wording ('[قلت: ولفظه: "..."]', '[قلت: هو مختصر بلفظ:', 'قلت: ولفظه "..."')
ALBANI_SUPPLIED_WORDING_RE = re.compile(
    r"^\[?\s*قلت\s*[:،]\s*(?:هو\s+مختصر\s+)?(?:بلفظ|ولفظه)\s*[:،]?\s*(.*)$"
)
# Mid-hadith bridging '(قلت): فذكر ... قال:/زاد:/قال فيه:' where prophetic speech follows on subsequent lines
HAYTHAMI_BRIDGE_END_RE = re.compile(r"(?:قال|زاد|قال\s+فيه)\s*[:،]?\s*$")

# ---------------------------------------------------------------------------
# 2. Speaker / Sahabi Resolution & Isnad Stripping
# ---------------------------------------------------------------------------

# Verified family-chain resolutions for the 11 'عن أبيه / أمه / عمه' chains in 14440
RELATIVE_SPEAKER_MAP: dict[tuple[str, str], str] = {
    ("يحيي بن طلحه", "امه"): "سعدى المرية",
    ("عبد الرحمن بن ابي عمره", "ابيه"): "أبو عمرة الأنصاري",
    ("عبد الله بن بريده", "ابيه"): "بريدة بن الحصيب",
    ("عبد الرحمن بن ابان", "ابيه"): "أبان بن عثمان",
    ("معاويه بن قره", "ابيه"): "قرة بن إياس",
    ("عطاء بن السائب", "ابيه"): "السائب",
    ("ابو مالك الاشجعي", "ابيه"): "طارق بن أشيم الأشجعي",
    ("عمر بن ابي بكر بن عبد الرحمن بن الحارث بن هشام", "ابيه"): "أبو بكر بن عبد الرحمن",
    ("ابن لعبد الله بن انيس", "ابيه"): "عبد الله بن أنيس",
    ("هشام بن عروه", "ابيه"): "عروة بن الزبير",
    ("زياد بن علاقه", "عمه"): "قطبة بن مالك",
}

INHERIT_TARIQ_UNVOC_RE = re.compile(
    r"^(?:و?\[?\s*(?:في|من)\s+(?:طريق|روايه|لفظ)\s*(?:اخري|اخر)?\s*\]?\s*"
    r"(?:(?:عنهما|عنهم|عنها|عنه|عروه\s+عنها)\b)?|"
    r"و?(?:في\s+(?:اخري|ثالثه|رابعه|خامسه)\s*(?:عنها|عنه)?)|"
    r"و?عن(?:هما|هم|ها|ه)(?=[\s،,:؛]|$)|"
    r"فذكر\s+باسناده\b)"
)

PROPHET_EPITHET_PREFIX = (
    r"(?<!مولي\s)(?<!زوج\s)(?<!امراه\s)(?<!بنت\s)(?<!ابن\s)(?<!عم\s)(?<!خال\s)"
    r"(?<!خادم\s)(?<!صاحب\s)(?<!اصحاب\s)(?<!ازواج\s)(?<!حجر\s)(?<!مسجد\s)(?<!قبر\s)"
)

PROPHET_ANCHOR_NORM_RE = re.compile(
    PROPHET_EPITHET_PREFIX
    + r"(?:رسول\s+الله|النبي|للنبي|لرسول\s+الله|نبي\s+الله|رسول\s+نهي|ان\s+رسول)\b|"
    r"صلي\s+الله\s+عليه\s+وسلم|\bيرفعه\b|\bرفعه\b|"
    r"علي\s+عهد\s+(?:رسول\s+الله|النبي)\b|من\s+السنه\b|في\s+اول\s+الاسلام\b|"
    r"كنا\s+ننهي\b|فانزل\s+الله\b|فنزلت\b"
)

QUDSI_UNVOC_RE = re.compile(
    r"(?:عن\s+(?:ربه|الله)\s*(?:تعالي|عز\s+وجل|تبارك\s+وتعالي|جل\s+وعلا|انه\s+قال)|"
    r"يرويه\s+عن\s+ربه|فيما\s+يروي\s+عن\s+(?:ربه|الله)|"
    r"(?<!كما\s)\[?\s*(?:قال|يقول)\s+الله(?:\s+(?:تعالي|عز\s+وجل|تبارك\s+وتعالي|جل\s+وعلا))?(?:\s+\[?لملايكته\]?)?\s*\]?\s*[:\"«](?![\s:،\"«]*__QURAN__)|"
    r"يقول\s+الرب\s*[:\"«](?![\s:،\"«]*__QURAN__)|"
    r"قال\s+ربكم\s*[:\"«](?![\s:،\"«]*__QURAN__)|"
    r"قال\s+ربنا\s*[:\"«](?![\s:،\"«]*__QURAN__))"
)

# Pure reference-only pointer stubs (folded into previous item's internal_takhrij)
ZIYADAH_GUARD_NORM_RE = re.compile(
    r"(?:الا\s+انه|غير\s+انه|وزاد|زاد\s+فيه|وقال\s+فيه|وذكر\s+فيه|ولفظه|بلفظ|\"|«)"
)
PURE_STUB_END_NORM_RE = re.compile(
    r"(?:مثله|بمثله|نحوه|بنحوه|فذكر\s+نحوه|فذكر\s+مثله|فذكر\s+الحديث|فذكر\s+بعضه|"
    r"بنحو\s+ما\s+تقدم|بمثل\s+ما\s+تقدم)\s*$"
)


def _p_int(s: str) -> int:
    return int(s.translate(ARABIC_CHAR_MAP))


def _map_unvoc_pos_to_orig(
    orig: str, target_unvoc_idx: int, *, include_trailing_diacritics: bool = False
) -> int:
    clean_pos = 0
    i = 0
    n = len(orig)
    while i < n and clean_pos < target_unvoc_idx:
        if not DIACRITICS_RE.match(orig[i]):
            clean_pos += 1
        i += 1
    if include_trailing_diacritics:
        while i < n and DIACRITICS_RE.match(orig[i]):
            i += 1
    return i


def _strip_leading_punct(text: str) -> str:
    i = 0
    n = len(text)
    while i < n and (DIACRITICS_RE.match(text[i]) or text[i] in " ،,:؛.-ـ\n\t"):
        i += 1
    return text[i:].strip()


def _extract_page_fn_nums(fn_raw: str) -> set[int]:
    """Return footnote numbers explicitly defined in a page's footnote section."""
    nums: set[int] = set()
    if not fn_raw:
        return nums
    for m in FN_DEF_NUM_RE.finditer(fn_raw):
        v = _p_int(m.group(1))
        if 1 <= v <= 12:
            nums.add(v)
    return nums


def _parse_page_footnotes(pages_raw: list[tuple[int, str]]) -> dict[tuple[int, int], str]:
    """Build stitched (page_idx1, fn_num) -> footnote_text map handling '=' continuations."""
    fn_map: dict[tuple[int, int], str] = {}
    last_key: tuple[int, int] | None = None
    marker_split_re = re.compile(r"(?:^|\n)\s*\(([٠-٩0-9]{1,2})\)\s*")

    for p, fn_raw in pages_raw:
        if not fn_raw:
            continue
        text = clean_raw_markup(fn_raw, preserve_newlines=True)
        if not text:
            continue
        lines = text.splitlines()
        cur_num: int | None = None
        buf: list[str] = []

        def _flush() -> None:
            nonlocal last_key
            if cur_num is not None and buf:
                joined = " ".join(buf).strip()
                fn_map[(p, cur_num)] = joined
                last_key = (p, cur_num)

        for ln in lines:
            s = ln.strip()
            if not s:
                continue
            if s.startswith("="):
                cont = s.lstrip("= ").strip()
                if last_key is not None and cont:
                    fn_map[last_key] = (fn_map[last_key] + " " + cont).strip()
                continue
            # Support inline '(١) ... (٢) ...' on the same line
            m_start = re.match(r"^\(([٠-٩0-9]{1,2})\)\s*(.*)$", s)
            if m_start:
                _flush()
                cur_num = _p_int(m_start.group(1))
                rest = m_start.group(2).strip()
                # Check if another '(N)' follows inline on the same line
                sub_parts = re.split(r"\s+\(([٠-٩0-9]{1,2})\)\s+", rest)
                if len(sub_parts) == 1:
                    buf = [rest] if rest else []
                else:
                    buf = [sub_parts[0].strip()] if sub_parts[0].strip() else []
                    _flush()
                    for k in range(1, len(sub_parts), 2):
                        cur_num = _p_int(sub_parts[k])
                        buf = [sub_parts[k + 1].strip()] if sub_parts[k + 1].strip() else []
                        _flush()
                    cur_num = None
                    buf = []
            else:
                if cur_num is not None:
                    buf.append(s)
                elif last_key is not None:
                    fn_map[last_key] = (fn_map[last_key] + " " + s).strip()
        _flush()
    return fn_map


def _strip_footnote_markers_preserving_quran(
    text: str, page_fn_nums: set[int]
) -> tuple[str, list[int]]:
    """Strip inline footnote markers '(١)'..'(٩)' while strictly protecting Quranic ﴿...﴾ spans."""
    if not text or "(" not in text:
        return text, []

    # Mask multi-line ﴿...﴾ spans first so verse numbers like '(١٥)' in #2119 are NEVER touched!
    quran_spans: list[str] = []

    def _mask_q(m: re.Match[str]) -> str:
        quran_spans.append(m.group(0))
        return f"@@QURAN_{len(quran_spans) - 1}@@"

    masked = QURAN_SPAN_RE.sub(_mask_q, text)
    found_nums: list[int] = []

    def _repl_fn(m: re.Match[str]) -> str:
        num = _p_int(m.group(1))
        # Protect genuine cross-references like 'رقم (١٢)', 'رواية (١٨٢)', 'تحت حديث (٩٥١)', 'سورة (١٥)'
        # without blocking 'الحديث (٣)' or 'فذكر الحديث (١)'!
        prefix_ctx = masked[max(0, m.start() - 16) : m.start()]
        if re.search(r"(?:^|\s)(?:رقم|برقم|رواية|سورة|تحت\s+حديث)\s*$", prefix_ctx):
            return m.group(0)
        # Strip if explicitly defined on the page(s) of this hadith OR a standard small marker (1..6)
        if num in page_fn_nums or (1 <= num <= 6):
            found_nums.append(num)
            return " "
        return m.group(0)

    cleaned = re.sub(r"\(([٠-٩0-9]{1,2})\)", _repl_fn, masked)
    # Restore Quranic spans verbatim
    for idx, qtxt in enumerate(quran_spans):
        cleaned = cleaned.replace(f"@@QURAN_{idx}@@", qtxt)

    # Tidy spacing around punctuation left after marker removal
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r" ([،,:؛\.؟!])", r"\1", cleaned)
    cleaned = re.sub(r"\n ", "\n", cleaned)
    return cleaned.strip(), found_nums


def _strip_unbalanced_mustadrak_closing_bracket(text: str, *, is_mustadrak: bool) -> str:
    """Remove the outer closing ']' of Al-Albani's Mustadrak ('[N2 - ...]') without touching inline '[word]'."""
    s = text.strip()
    if not s:
        return s
    # Only strip a trailing closing ']' if brackets are unbalanced (more ']' than '[')
    # OR if is_mustadrak and the text ends with '].' / '"]' / ']'
    if s.count("]") > s.count("[") or (is_mustadrak and re.search(r"\]\s*[\.!؟\"]*\s*$", s)):
        if s.count("]") > s.count("["):
            # Remove the rightmost ']' near the end
            idx = s.rfind("]")
            if idx != -1 and idx >= len(s) - 6:
                s = s[:idx] + s[idx + 1 :]
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def _is_verdict_line(line: str) -> bool:
    """True if line is a standalone Al-Albani grading/takhrij line."""
    s = line.strip()
    if not s or s.startswith(('"', "«")) and not s.startswith('"صحيح أبي داود"'):
        return False
    unvoc = strip_diacritics(s).translate(ARABIC_CHAR_MAP)
    if not VERDICT_OPEN_UNVOC_RE.match(unvoc):
        return False
    if (
        "-" in s
        or "–" in s
        or "/" in s
        or '"' in s
        or VERDICT_REF_HINT_UNVOC_RE.search(unvoc)
        or len(unvoc.split()) <= 4
    ):
        return True
    return False


def classify_albani_verdict(
    verdict_text: str,
    *,
    prev_grade: GradeTier = "sahih",
) -> tuple[GradeTier, str, str]:
    """Classify Al-Albani's grading line in Sahih Mawarid al-Zam'an (14440).

    Returns: (grade_tier, grade_authenticated_by, grade_note_ar)
    Note: All 2,237 entries in Sahih Mawarid al-Zam'an were pre-filtered by Al-Albani as
    Sahih or Hasan (0 consensus-weak entries). Partial caveats ('دون قوله ... فإنه شاذ/منكر')
    and #1658 ('صحيح لغيره المرفوع فقط، والقصة ضعيفة...') are preserved verbatim in grade_note_ar.
    """
    cleaned = clean_raw_markup(verdict_text, preserve_newlines=False).strip()
    if not cleaned:
        return (
            "sahih",
            "الألباني (إدراج في صحيح موارد الظمآن)",
            "مدرج في صحيح موارد الظمآن (لم يُطبع سطر التخريج المختصر في الأصل)",
        )

    norm = normalize_ar(cleaned)
    # Bare cross-reference ('انظر ما قبله' in #222)
    if re.match(r"^انظر\s+ما\s+قبله\b", norm):
        return prev_grade, "الألباني", cleaned

    # Explicit Sahih / Hasan-Sahih / OCR typo 'صحح' (#629) / '"صحيح أبي داود"' (#2039)
    if re.match(
        r"^(?:صحيح|صحح|حسن\s+صحيح|اسناده\s+صحيح|صحيح\s+الاسناد|صحيح\s+ابي\s+داود)\b",
        norm,
    ):
        return "sahih", "الألباني", cleaned

    if re.match(r"^(?:حسن|اسناده\s+حسن|حسن\s+الاسناد)\b", norm):
        return "hasan", "الألباني", cleaned

    # Multi-clause #81 or fallback scan
    if "صحيح" in norm:
        return "sahih", "الألباني", cleaned
    if "حسن" in norm:
        return "hasan", "الألباني", cleaned

    return "sahih", "الألباني (إدراج في صحيح موارد الظمآن)", cleaned


def _clean_sahabi(raw_name: str) -> str:
    s = clean_raw_markup(raw_name, preserve_newlines=False)
    s = LIGATURE_RE.sub("", s)
    # Strip inline footnote markers inside speaker name like 'حيان (١) أبي النضر'
    s = re.sub(r"\([٠-٩0-9]{1,2}\)", " ", s)
    # Strip spelled-out taraddi / eulogy
    s = re.sub(
        r"\s*(?:ع[ًٌٍَُِْ]*ل[ًٌٍَُِْ]*ي[ًٌٍَُِْ]*ه[ًٌٍَُِْ]*\s+)?ر[ًٌٍَُِْ]*ض[ًٌٍَُِْ]*[وي][ًٌٍَُِْ]*ا?ن?[ٌَُِ]?\s+"
        r"ا?ل[ًٌٍَُِْ]*ل[ًٌٍََُِّْ]*ه[ًٌٍَُِْ]*(?:\s+ت[ًٌٍَُِْ]*ع[ًٌٍَُِْ]*ال[ًٌٍَُِْ]*[ىي])?"
        r"(?:\s+ع[ًٌٍَُِْ]*ل[ًٌٍَُِْ]*ي[ًٌٍَُِْ]*ه(?:ما|م)?|\s+ع[ًٌٍَُِْ]*ن[ًٌٍَُِْ]*ه(?:ا|ما|م|ن)?)?",
        "",
        s,
    )
    # Strip parenthetical editorial descriptions after a dash (e.g. '- وكان من الصحابة -', '- وكانت تحت ابن أبي قتادة -',
    # '- وكان اسمه في الجاهلية (زحم) -', '- يعني: ابن مسعود -', '- امرأة عبد الله بن مسعود ... -', '- الذي جعل رسول الله ... -')
    # Preserve alternative-name uncertainty like 'أبي سعيد - أو أبي سعد - بن أبي فضالة' and 'أبي سعيد - أو أبي هريرة -'!
    s = re.sub(
        r"\s*:?\s*[-–—]\s*(?!أ[ًٌٍَُِْ]*و\s+)(?:و?(?:كان(?:ت)?|هو|هي|يعني|رجل|امرأة|الذي|أخت|عم|مولى|صاحب|راعي|زوج)\b[^\n]*)$",
        "",
        s,
    )
    # Strip inline parenthetical glosses '(هو الشعبيّ)', '(هو ابن عمرو)' -> resolve cleanly when 'عبد الله (هو ابن عمرو)'
    m_gloss = re.search(r"\(\s*هو\s+([^\)\n]{2,35})\)?", s)
    if m_gloss:
        inner = m_gloss.group(1).strip()
        if normalize_ar(inner).startswith(("ابن ", "ابو ", "ابي ")):
            # 'عبد الله (هو ابن عمرو)' -> 'عبد الله بن عمرو'
            s = re.sub(r"\s*\(\s*هو\s+[^\)\n]{2,35}\)?", f" ({inner})", s)
            s = re.sub(r"\s*\([^\)]*\)", "", s)
            if "عبد الله" in normalize_ar(s) and "عمرو" in normalize_ar(inner):
                s = "عبد الله بن عمرو"
            elif "عبد الله" in normalize_ar(s) and "مسعود" in normalize_ar(inner):
                s = "عبد الله بن مسعود"
            elif "عبد الله" in normalize_ar(s) and "سلام" in normalize_ar(inner):
                s = "عبد الله بن سلام"
        else:
            s = re.sub(r"\s*\(\s*هو\s+[^\)\n]{2,35}\)?", "", s)
    # Also resolve 'عبد الله - يعني: ابن مسعود/ابن سلام'
    if re.search(r"يعني\s*[:،]?\s*ابن\s+مسعود", raw_name):
        return "عبد الله بن مسعود"
    if re.search(r"يعني\s*[:،]?\s*ابن\s+سلام", raw_name):
        return "عبد الله بن سلام"
    if re.search(r"يعني\s*[:،]?\s*أبا\s+مالك", raw_name):
        return "الحارث الأشعري (أبو مالك)"
    # Strip trailing appositive epithets containing Prophet ('مولى رسول الله', 'صاحب رسول الله', 'زوج النبي', 'راعي رسول الله')
    # Diacritic-agnostic via unvocalized offset mapping so 'زوجِ النبيَّ' / 'صاحبِ رسول الله' are always caught!
    s = s.replace("[", "").replace("]", "")
    s = re.sub(r"\s+", " ", s).strip(" ،,:؛.-ـ«»\"'()")
    s_unvoc = strip_diacritics(s).translate(ARABIC_CHAR_MAP)
    m_ep = re.search(
        r"\s*[-–—]?\s*(?:مولي|زوج(?:ه)?|صاحب(?:ه)?|راعي|خادم|اخت)\s+(?:رسول\s+الله|النبي)\b.*$",
        s_unvoc,
    )
    if m_ep:
        s = s[: _map_unvoc_pos_to_orig(s, m_ep.start())].strip(" ،,:؛.-ـ«»\"'()")
        s_unvoc = strip_diacritics(s).translate(ARABIC_CHAR_MAP)
    # Strip trailing Quran topic clause ': في قوله: ﴿...﴾' (#849)
    m_qtop = re.search(r"\s*:\s*في\s+قوله.*$", s_unvoc)
    if m_qtop:
        s = s[: _map_unvoc_pos_to_orig(s, m_qtop.start())].strip(" ،,:؛.-ـ«»\"'()")
        s_unvoc = strip_diacritics(s).translate(ARABIC_CHAR_MAP)
    # Strip trailing reporting/elevation clauses (diacritic-agnostic!)
    m_trail = re.search(
        r"(?:،\s*|\s*:\s*|\s+)(?:"
        r"(?:و)?(?:رفعه|يرفعه|رفع\s+الحديث|يبلغ\s+به)\b.*|"
        r"(?:انه(?:ما|م|ا)?(?:\s+(?:قال|قالت|بلغهما|شهدا|سمعا|اخبره))?|"
        r"قال(?:ت|ا)?|حدثه|يحدث)\s*$)",
        s_unvoc,
    )
    if m_trail:
        s = s[: _map_unvoc_pos_to_orig(s, m_trail.start())].strip(" ،,:؛.-ـ«»\"'()")
    s = re.sub(r"\s+", " ", s).strip(" ،,:؛.-ـ«»\"'()")
    s = re.sub(r"^(?:و[ًٌٍَُِْ]*\s*)?(?:ع[ًٌٍَُِْ]*ن[ِْ]?\.?\s+)", "", s).strip()
    sn = normalize_ar(s)
    if (
        not sn
        or sn in {"رسول الله", "النبي", "نبي الله", "الله", "انه", "انها", "هو", "هي", "ابيه", "امه", "عمه"}
        or sn.startswith(("رسول الله", "النبي", "نبي الله"))
    ):
        return ""
    if ("رسول الله" in sn or "النبي" in sn) and not re.search(
        r"(?:مولي|زوج|صاحب|اصحاب|خادم|عم|ابن عم|اخت|امراه|راعي)\s+(?:رسول الله|النبي)", sn
    ):
        return ""
    return s[:90]


def _extract_mawarid_speaker_and_matn(
    matn_lines: list[str],
    *,
    prev_sahabi: str = "",
) -> tuple[str, str]:
    """Extract (sahabi_name, clean_matn_original) from Sahih Mawarid body lines.

    Handles:
      - Standard single-link 'عن <الصحابي>، قال: ...' (96.2% of book)
      - Two/three-link chains 'عن <تابعي>، عن <صحابي>...' (31 cases)
      - Parallel dual Sahabah 'عن عائشة، وعن أبي هريرة:' (keeps both Sahabah!)
      - Family-chain relatives 'عن <ابن>، عن أبيه/أمه/عمه' (11 verified mappings)
      - Inherited/Tariq intros 'وفي رواية عنه' / 'ومن طريق أخرى عنها' / 'وعنها' / 'وفي لفظ'
      - Non-'عن' openings ('قال ابن عمر:', 'سمعت عائشة تقول:', 'حدثنا بريدة:', #405, #924)
    """
    if not matn_lines:
        return prev_sahabi, ""

    full_text = "\n".join(matn_lines).strip()
    first = matn_lines[0].strip()
    rest_lines = matn_lines[1:]
    rest_joined = "\n".join(rest_lines).strip()
    first_unvoc = strip_diacritics(first).translate(ARABIC_CHAR_MAP)
    first_norm = normalize_ar(first)

    def _combine(first_tail: str) -> str:
        t = _strip_leading_punct(first_tail)
        if t and rest_joined:
            return f"{t}\n{rest_joined}".strip()
        return (t or rest_joined).strip()

    # Special Case A: #405 ('عن محمد بن جحادة: حدثنا عبد الجبار بن وائل بن حجر، قال: كنت غلاما لا أعقل صلاة أبي...')
    if "عبد الجبار بن وايل بن حجر" in first_norm or "عبد الجبار بن وائل بن حجر" in first:
        idx_qala = first.find("قال:")
        if idx_qala != -1:
            return "وائل بن حجر", _combine(first[idx_qala:])

    # Special Case B: #2022 ('حدثنا بريدة بن الحصيب:')
    m_hadd = re.match(r"^حدثن[اي]\s+([^،,:؛\-]+)\s*[:،]\s*(.*)$", first_unvoc)
    if m_hadd:
        sah = _clean_sahabi(
            first[
                _map_unvoc_pos_to_orig(first, m_hadd.start(1)) : _map_unvoc_pos_to_orig(
                    first, m_hadd.end(1), include_trailing_diacritics=True
                )
            ]
        )
        tail = first[_map_unvoc_pos_to_orig(first, m_hadd.start(2)) :]
        matn = _combine(tail)
        if sah and len(normalize_ar(matn).split()) >= 2:
            return sah, matn

    # Special Case C: #924 (dropped 'عن': 'أبي هريرة، قال: قال رسول الله - ﷺ -:')
    if first_norm.startswith("ابي هريره"):
        m_cut = re.search(r"[,،:]\s*(?=(?:قال|ان|عن))", first)
        if m_cut:
            return "أبي هريرة", _combine(first[m_cut.end() :])

    # Special Case D: Inherit / Tariq openings ('وفي رواية عنه...', 'ومن طريق آخر عن عائشة...', 'وعنها:', 'وفي لفظ:')
    if INHERIT_TARIQ_UNVOC_RE.match(first_unvoc):
        # Check if an explicit 'عن <Name>' follows inside the first line (word-boundary safe so 'الخولاني' is NEVER split!)
        m_exp_an = re.search(
            r"(?:^|\s)عن\s+([^\n،:؛\"«]{2,55}?)"
            r"(?=(?:\s*،\s*|\s+)(?:قال|قالت|ان\s+|انه|انها|عن\s+(?:النبي|رسول)|سمع|راي|يقول|تقول)\b|\s*[:،]|$)",
            first_unvoc,
        )
        if m_exp_an:
            raw_cand = first[
                _map_unvoc_pos_to_orig(first, m_exp_an.start(1)) : _map_unvoc_pos_to_orig(
                    first, m_exp_an.end(1), include_trailing_diacritics=True
                )
            ]
            cand_norm = normalize_ar(raw_cand)
            if not re.match(r"^(?:النبي|رسول\s+الله|نبي\s+الله)\b", cand_norm):
                sah = _clean_sahabi(raw_cand)
                if sah:
                    tail = first[_map_unvoc_pos_to_orig(first, m_exp_an.end(1), include_trailing_diacritics=True) :]
                    matn = _combine(tail)
                    if len(normalize_ar(matn).split()) >= 2:
                        return sah, matn
        # Otherwise inherit previous Sahabi (longer alternatives FIRST so 'عنها' doesn't leave 'ا:'!)
        m_clean_pref = re.match(
            r"^(?:و?(?:في|من)\s+(?:طريق|روايه|لفظ)\s*(?:اخري|اخر)?\s*(?:عروه\s+)?(?:عنهما|عنهم|عنها|عنه)?|"
            r"و?في\s+(?:اخري|ثالثه|رابعه|خامسه)\s*(?:عنها|عنه)?|و?عن(?:هما|هم|ها|ه))\s*[,،:؛\-]*\s*(.*)$",
            first_unvoc,
        )
        if m_clean_pref:
            tail = first[_map_unvoc_pos_to_orig(first, m_clean_pref.start(1)) :]
            matn = _combine(tail)
            if len(normalize_ar(matn).split()) >= 2:
                return prev_sahabi, matn
        return prev_sahabi, full_text

    # Special Case E: Direct 'قال <صحابي>:' or 'سمعت <صحابي> يقول/تقول:' (#49, #74, #123, #249, #348, #406, #597)
    m_direct = re.match(
        r"^(?:قال|قالت|سمعت)\s+([^\n:،\"«]{2,85}?)(?:\s*،?\s*(?:يقول|تقول)\s*)?[:،]\s*(.*)$",
        first_unvoc,
    )
    if m_direct and not first_unvoc.startswith(("قال رسول", "قال النبي", "سمعت رسول", "سمعت النبي")):
        raw_sp = first[
            _map_unvoc_pos_to_orig(first, m_direct.start(1)) : _map_unvoc_pos_to_orig(
                first, m_direct.end(1), include_trailing_diacritics=True
            )
        ]
        sah = _clean_sahabi(raw_sp)
        if sah:
            tail = first[_map_unvoc_pos_to_orig(first, m_direct.start(2)) :]
            matn = _combine(tail)
            if len(normalize_ar(matn).split()) >= 2:
                return sah, matn

    # Standard Case F: 'عن <Speaker>...' or '[عن <Speaker>]' or 'عن. <Speaker>'
    if re.match(r"^\[?\s*و?عن\.?\s+", first_unvoc):
        # Find where the speaker/isnad intro ends on the first line.
        # Note: Do NOT break on 'النبي/رسول الله' inside a dash-delimited editorial gloss '- ... -'!
        # First mask dash-gloss spans '- ... -' ONLY when scanning for the break position (same char length!).
        scan_unvoc = first_unvoc
        for gm in re.finditer(r"-\s*(?:و?(?:كان|كانت|هو|هي|الذي|يعني|رجل|امرأه|امراه|اخت|عم|مولي|صاحب)\b[^\-]{2,110}?)\s*-", scan_unvoc):
            # Preserve exact length using spaces so offsets stay 1-to-1!
            scan_unvoc = scan_unvoc[: gm.start()] + (" " * (gm.end() - gm.start())) + scan_unvoc[gm.end() :]

        intro_break_re = re.compile(
            r"(?:(?:(?<=\s)|(?<=[،,:؛\]])|(?<=،))"
            r"(?=(?:عن\s+(?:النبي|رسول\s+الله|نبي\s+الله)\b|"
            r"ان\s+(?:رسول(?:\s+الله)?|النبي|نبي\s+الله|النعمان|ميمونه)\b|"
            r"(?:يرفعه|رفعه|رفع\s+الحديث|يبلغ\s+به)\s+(?:(?:الي|عن)\s+)?(?:النبي|رسول)|"
            r"(?:قال|قالت|قالا|قالوا|فقال|يقول|تقول)\s*(?:[:،\"«]|\.{2,}|\s+(?:رسول|النبي|صلي|كان|سمعت|رايت|كنت|لما|ان|لا|من|له\s+رسول))|"
            r"(?:انه|انها|انهما|انهم)\s+(?:قال|قالت|سمع|سمعا|راي|كان|سيل|سال|اتي|صلي|بعث|خرج|دخل|كتب|اخبره|حدثه|توضا|شهدا|بلغهما)|"
            r"(?:سمع|سمعت|راي|رايت|سال|سيل|سالت|سيلت|كتب|بعث|حدثه)\s+(?:رسول|النبي|ابنا|عائشه|عايشه|عمر|ابا|ابن|ان\s+رسول)|"
            r"\.{3}))|"
            r"(?=[:«\"]))"
        )
        m_brk = intro_break_re.search(scan_unvoc, pos=3)
        if m_brk:
            intro_end_unvoc = m_brk.start()
        else:
            intro_end_unvoc = len(first_unvoc)

        intro_orig = first[: _map_unvoc_pos_to_orig(first, intro_end_unvoc, include_trailing_diacritics=True)]
        tail_orig = first[_map_unvoc_pos_to_orig(first, intro_end_unvoc, include_trailing_diacritics=True) :]

        # Check if intro_orig has multiple 'عن' links or parallel dual Sahabah
        intro_unvoc = strip_diacritics(intro_orig).translate(ARABIC_CHAR_MAP)
        link_matches = list(re.finditer(r"(?:^|[\s،,\[])(و?\[?و?\]?\s*عن\.?)\s+", intro_unvoc))
        if len(link_matches) >= 2:
            links_orig: list[tuple[bool, str]] = []
            for idx_l, lm in enumerate(link_matches):
                is_and = "و" in lm.group(1) and idx_l > 0
                s_u = lm.end()
                e_u = link_matches[idx_l + 1].start() if idx_l + 1 < len(link_matches) else len(intro_unvoc)
                chunk = intro_orig[
                    _map_unvoc_pos_to_orig(intro_orig, s_u) : _map_unvoc_pos_to_orig(
                        intro_orig, e_u, include_trailing_diacritics=True
                    )
                ]
                links_orig.append((is_and, chunk))

            last_is_and, last_raw = links_orig[-1]
            last_norm = normalize_ar(last_raw)
            prev_raw = links_orig[-2][1]
            prev_norm = normalize_ar(prev_raw)

            resolved_rel = ""
            if last_norm.startswith("امه ") and len(last_norm.split()) >= 2:
                resolved_rel = _clean_sahabi(re.sub(r"^أ[ًٌٍَُِْ]*م[ًٌٍََُِّْ]*ه[َُِ]?\s+", "", last_raw.strip()))
            elif last_norm.startswith("اخته ") and len(last_norm.split()) >= 2:
                resolved_rel = _clean_sahabi(re.sub(r"^أ[ًٌٍَُِْ]*خ[ًٌٍَُِْ]*ت[ًٌٍَُِْ]*ه[َُِ]?\s+", "", last_raw.strip()))
            else:
                for rel_tok in ("ابيه", "امه", "عمه"):
                    if last_norm == rel_tok or last_norm.startswith(rel_tok + " "):
                        for (k_prev, k_rel), k_ans in RELATIVE_SPEAKER_MAP.items():
                            if k_rel == rel_tok and (k_prev in prev_norm or prev_norm in k_prev):
                                resolved_rel = k_ans
                                break
                        break

            if resolved_rel:
                sah = resolved_rel
            elif last_is_and:
                s1 = _clean_sahabi(prev_raw)
                s2 = _clean_sahabi(last_raw)
                if s1 and s2 and "يحيي بن سعيد عن رجل" not in normalize_ar(intro_orig):
                    sah = f"{s1} و{s2}"
                else:
                    sah = s1 or s2
            else:
                if "عائشه" in prev_norm or "عايشه" in normalize_ar(links_orig[0][1]):
                    sah = _clean_sahabi(links_orig[0][1])
                else:
                    sah = _clean_sahabi(last_raw) or _clean_sahabi(prev_raw)
        else:
            sah = _clean_sahabi(intro_orig)

        if sah:
            matn = _combine(tail_orig)
            if len(normalize_ar(matn).split()) >= 2:
                return sah, matn
            if tail_orig.strip():
                return sah, _combine(tail_orig)
            return sah, full_text

    # Fallback: keep original intact
    return prev_sahabi, full_text


def _is_pure_pointer_stub(matn_orig: str, raw_first_line: str, editorial_notes: list[str] | None = None) -> bool:
    """True ONLY for empty reference-only stubs ('... مثله' / 'فذكر نحوه' without Matn or Ziyadah)."""
    mn = normalize_ar(matn_orig)
    if ZIYADAH_GUARD_NORM_RE.search(matn_orig) or ZIYADAH_GUARD_NORM_RE.search(mn):
        return False
    words = mn.split()
    if len(words) <= 22 and PURE_STUB_END_NORM_RE.search(mn):
        return True
    # Also fold short framing lead-ins whose entire body was '(قلت): فذكر نحوه / فذكر الحديث بنحو ما تقدم' (#213, #272)
    if editorial_notes and len(words) <= 18:
        ed_norm = normalize_ar(" ".join(editorial_notes))
        if re.search(r"فذكر\s+(?:نحوه|مثله|الحديث\s+بنحو\s+ما\s+تقدم)", ed_norm):
            return True
    if len(words) <= 5 and re.search(r"(?:مثله|نحوه|فذكر|باسناده)", normalize_ar(raw_first_line)):
        return True
    return False


def _classify_mawarid_narration_type(
    matn_orig: str,
    verdict_text: str,
    *,
    is_continuation_of_marfu: bool = False,
) -> NarrationType:
    """Classify narration type (qudsi / marfu / mawquf) with Quranic guard and Albani verdict hints."""
    v_norm = normalize_ar(verdict_text)

    # 1. Explicit Albani mawquf override (e.g., #1549: 'والأصح - أو الصحيح - أنه موقوف')
    if re.search(r"(?:الاصح|الصحيح|الراجح)\s*(?:او\s+الصحيح\s*)?انه\s+موقوف", v_norm):
        return "mawquf"

    # 2. Explicit Albani marfu confirmation (e.g. #1627: 'صحيح - "الصحيحة" (٦٠١) مرفوعًا')
    if re.search(r"\bمرفوعا\b|\bالمرفوع\s+منه\b", v_norm):
        return "marfu"

    # 3. Authentic Qudsi detection (strictly masking Quranic ﴿...﴾ citations)
    no_q = QURAN_SPAN_RE.sub(" __QURAN__ ", matn_orig)
    unvoc_no_q = strip_diacritics(expand_islamic_ligatures(no_q)).translate(ARABIC_CHAR_MAP)
    if PROPHET_ANCHOR_NORM_RE.search(normalize_ar(matn_orig)) or is_continuation_of_marfu:
        if QUDSI_UNVOC_RE.search(unvoc_no_q):
            # Reject false Qudsi narrative quotes like 'قال الله في كتابه' / 'فيقول: الله' / 'قال الله ... ﴿...﴾'
            if not re.search(
                r"(?:قال|يقول)\s+الله(?:\s+(?:تعالي|عز\s+وجل))?\s+في\s+كتابه|"
                r"فيقول\s*:\s*الله\b",
                unvoc_no_q,
            ):
                return "qudsi"
        return "marfu"

    # 4. Remaining ~15 items without explicit Prophet mention: check if continuation of marfu or genuine Mawquf
    if is_continuation_of_marfu:
        return "marfu"

    # Explicit Sahabi act/saying without prophetic anchor (#324, #364, #443, #1029, #1260, #1829, #1894, #1901, #1913)
    return "mawquf"


# ---------------------------------------------------------------------------
# 3. Main Isolated Parser Class (book_id = 14440)
# ---------------------------------------------------------------------------

@register_parser
class SahihMawaridParser(BaseBookParser):
    """Isolated Stage A parser for Sahih Mawarid al-Zam'an (14440 — Al-Albani)."""

    book_id = 14440

    def _build_toc_heading_map(self) -> dict[int, tuple[int, str]]:
        """Map 1-based toc-N id -> (level, cleaned title) from meta.indexes.headings."""
        headings = self.indexes.get("headings", [])
        # Note: toc-1..toc-1146 correspond sequentially to span id=toc-N; also index by (page, norm_title)
        toc_map: dict[int, tuple[int, str]] = {}
        for idx, h in enumerate(headings, 1):
            lvl = int(h.get("level") or 2)
            title = clean_raw_markup(str(h.get("title") or ""), preserve_newlines=False)
            if title:
                toc_map[idx] = (lvl, title)
        return toc_map

    def _build_page_heading_lookup(self) -> dict[tuple[int, str], int]:
        """Map (page_idx1, normalized_title_prefix) -> heading level from meta.indexes.headings."""
        lookup: dict[tuple[int, str], int] = {}
        for h in self.indexes.get("headings", []):
            p = int(h.get("page") or 0)
            lvl = int(h.get("level") or 2)
            title = clean_raw_markup(str(h.get("title") or ""), preserve_newlines=False)
            key = normalize_ar(title)[:40]
            if p and key:
                lookup[(p, key)] = lvl
        return lookup

    def parse(self) -> list[RawExtractedItem]:
        pages = self.pages
        page_level_lookup = self._build_page_heading_lookup()

        # Pass 1: Split every body/footnote page and stitch footnotes across '=' continuations
        page_bodies: dict[int, str] = {}
        page_fn_nums: dict[int, set[int]] = {}
        raw_fn_list: list[tuple[int, str]] = []
        for idx0, pg in enumerate(pages):
            idx1 = idx0 + 1
            if idx1 in SKIP_PAGES:
                continue
            raw_txt = html.unescape(str(pg.get("text") or ""))
            parts = FN_SEP_RE.split(raw_txt, maxsplit=1)
            body = parts[0]
            fn = parts[1].strip() if len(parts) > 1 else ""
            page_bodies[idx1] = body
            page_fn_nums[idx1] = _extract_page_fn_nums(fn)
            if fn:
                raw_fn_list.append((idx1, fn))

        fn_map = _parse_page_footnotes(raw_fn_list)

        # Pass 2: Stream lines across p91..p1053 (excl Vol 2 cover), tracking exact headings
        # and segmenting all 2,237 hadith blocks with 100.0% accountability.
        heading_stack: list[tuple[int, str]] = []

        def _push_heading(level: int, raw_title: str) -> None:
            t_clean = clean_raw_markup(raw_title, preserve_newlines=False)
            t_clean = re.sub(r"\([٠-٩0-9]{1,2}\)", "", t_clean)
            t_clean = re.sub(r"\s+", " ", t_clean).strip(" -–—")
            if t_clean.startswith("[") and t_clean.endswith("]"):
                t_clean = t_clean[1:-1].strip()
            # Strip stray unbalanced '[' or ']' inside headings (e.g. '٤٩ - باب [صلاة النساء خلف الرجال]')
            if t_clean.count("[") != t_clean.count("]"):
                t_clean = t_clean.replace("[", "").replace("]", "")
            t_clean = re.sub(r"\s+", " ", t_clean).strip(" -–—")
            if not t_clean:
                return
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, t_clean))

        def _current_chapter() -> str:
            return " > ".join(t for _, t in heading_stack)

        blocks: list[dict[str, Any]] = []
        cur: dict[str, Any] | None = None
        prev_n1 = 0
        in_colophon = False
        displaced_verdict_1460 = ""
        just_saw_heading = False

        for idx0, pg in enumerate(pages):
            p = idx0 + 1
            if p in SKIP_PAGES:
                continue
            vol_val = pg.get("vol")
            vol_str = str(vol_val) if vol_val is not None else None
            page_num = parse_arabic_int(str(pg.get("page"))) if pg.get("page") is not None else None
            body = page_bodies[p]

            for raw_ln in body.splitlines():
                s = raw_ln.strip()
                if not s or in_colophon:
                    continue

                # Stop at final colophon divider on p1053
                if p == 1053 and STARS_SEP_RE.match(s):
                    in_colophon = True
                    continue

                # Title span line (including 56 lines with trailing '-', '؟', '(١)' or p554 leading '١١ (١) -')
                if "<span" in s:
                    m_sp = TITLE_SPAN_RE.search(s)
                    if m_sp:
                        # Capture full line text without span tags so '١١ - باب...' / 'باب ...؟' stays complete
                        full_h = clean_raw_markup(s, preserve_newlines=False)
                        h_norm = normalize_ar(full_h)
                        lvl = page_level_lookup.get((p, normalize_ar(m_sp.group(2))[:40]))
                        if lvl is None:
                            if re.match(r"^(?:[0-9]{1,2}\s*[-–—]\s*)?كتاب\b", h_norm):
                                lvl = 1
                            elif re.match(r"^\[?ابواب\b", h_norm):
                                lvl = 2
                            else:
                                lvl = 3 if any(l == 2 and "ابواب" in normalize_ar(t) for l, t in heading_stack) else 2
                        else:
                            # Keep unnumbered sub-sections '[أبواب الجمعة]' / '[أبواب التطوع]' / '[أبواب صلاة الليل]' / '[أبواب]'
                            # under their parent Kitab (level 2) rather than popping '٥ - أبواب المواقيت' / '٤ - كتاب الصلاة'!
                            if lvl == 1 and re.match(r"^\[?ابواب\b", h_norm) and not re.match(r"^[0-9]{1,2}\s*[-–—]", h_norm):
                                lvl = 2
                            elif lvl == 2 and any(l == 2 and "ابواب" in normalize_ar(t) for l, t in heading_stack):
                                lvl = 3
                        _push_heading(lvl, full_h)
                        just_saw_heading = True
                    continue

                sc = clean_raw_markup(s, preserve_newlines=False)
                if not sc:
                    continue

                # Skip decorative dividers & empty-bab notices ('[ليس تحته حديث على شرط الكتاب]')
                if STARS_SEP_RE.match(sc) or EMPTY_BAB_RE.match(sc):
                    continue

                # Catch 4 unwrapped headings (p176, p711, p885, p1005)
                if UNWRAPPED_HEADING_RE.match(sc) and not re.match(
                    r"^[٠-٩0-9]{1,4}\s*[-–—]\s*[٠-٩0-9]{1,4}", sc
                ):
                    h_norm = normalize_ar(sc)
                    lvl = 1 if re.match(r"^(?:[0-9]{1,2}\s*[-–—]\s*)?(?:كتاب|ابواب)\b", h_norm) else 2
                    _push_heading(lvl, sc)
                    just_saw_heading = True
                    continue

                # Displaced verdict line of #1460 printed right under '٩ - سورة براءة' on p704 before #1459!
                if p == 704 and just_saw_heading and "كشف" in sc and "٢٤٨٥" in sc:
                    displaced_verdict_1460 = sc
                    just_saw_heading = False
                    continue

                # Inline mid-line hadith start (#447 on p257 and #2118 on p993)
                m_inl = HADITH_INLINE_START_RE.match(sc)
                if m_inl and not HADITH_DUAL_START_RE.match(sc):
                    before, n1_s, brk, n2_s, rest = m_inl.groups()
                    if cur is not None:
                        cur["lines"].append((p, before))
                    n1 = _p_int(n1_s)
                    cur = {
                        "n1": n1,
                        "n2": n2_s.translate(ARABIC_CHAR_MAP).strip(),
                        "is_mustadrak": bool(brk),
                        "vol": vol_str,
                        "page_num": page_num,
                        "chapter_ar": _current_chapter(),
                        "lines": [(p, rest)],
                        "pages": [p],
                    }
                    blocks.append(cur)
                    prev_n1 = n1
                    just_saw_heading = False
                    continue

                # Dual / Mustadrak hadith start
                m_d = HADITH_DUAL_START_RE.match(sc)
                if m_d:
                    n1_raw = _p_int(m_d.group(1))
                    is_must = bool(m_d.group(2))
                    n2_raw = m_d.group(3)
                    rest = m_d.group(5)
                    # Repair the 2 verified print typos (#1569 printed as 1596; #1692 printed as 1192)
                    n1 = n1_raw
                    if n1_raw == 1596 and prev_n1 == 1568:
                        n1 = 1569
                    elif n1_raw == 1192 and prev_n1 == 1691:
                        n1 = 1692
                    cur = {
                        "n1": n1,
                        "n2": n2_raw.translate(ARABIC_CHAR_MAP).strip(),
                        "is_mustadrak": is_must,
                        "vol": vol_str,
                        "page_num": page_num,
                        "chapter_ar": _current_chapter(),
                        "lines": [(p, rest)],
                        "pages": [p],
                    }
                    blocks.append(cur)
                    prev_n1 = n1
                    just_saw_heading = False
                    continue

                # Single-numbered hadith start (#798, #912, #920), strictly guarded against Matn list '١ -', '٢ -', '٣ -'
                m_s = HADITH_SINGLE_START_RE.match(sc)
                if m_s:
                    n1 = _p_int(m_s.group(1))
                    if abs(n1 - prev_n1) <= 25:
                        cur = {
                            "n1": n1,
                            "n2": "",
                            "is_mustadrak": False,
                            "vol": vol_str,
                            "page_num": page_num,
                            "chapter_ar": _current_chapter(),
                            "lines": [(p, m_s.group(2))],
                            "pages": [p],
                        }
                        blocks.append(cur)
                        prev_n1 = n1
                        just_saw_heading = False
                        continue

                if cur is not None:
                    cur["lines"].append((p, sc))
                    if p not in cur["pages"]:
                        cur["pages"].append(p)
                    just_saw_heading = False

        # Pass 3: Separate verdicts & Haythami remarks, clean footnote markers, extract speakers,
        # fold pure reference-only pointer stubs into previous item's internal_takhrij.
        items: list[RawExtractedItem] = []
        prev_sahabi = ""
        prev_grade: GradeTier = "sahih"
        prev_narration_type: NarrationType = "marfu"

        for blk in blocks:
            n1 = blk["n1"]
            n2 = blk["n2"]
            is_must = blk["is_mustadrak"]
            raw_lines: list[tuple[int, str]] = list(blk["lines"])

            # Split inline trailing verdict glued onto last line (#2101)
            if raw_lines:
                lp_last, txt_last = raw_lines[-1]
                m_tv = INLINE_TRAILING_VERDICT_RE.match(txt_last)
                if m_tv:
                    raw_lines[-1] = (lp_last, m_tv.group(1).strip())
                    raw_lines.append((lp_last, m_tv.group(2).strip()))

            # Detect verdict lines (both tail verdicts and mid-block clause verdicts like #81 & #1393)
            verdict_indices = [idx for idx, (_, lt) in enumerate(raw_lines) if _is_verdict_line(lt)]

            verdict_parts: list[str] = []
            editorial_notes: list[str] = []
            matn_line_pairs: list[tuple[int, str]] = []

            if verdict_indices:
                # Find the start of the trailing verdict block:
                # Normally the last verdict line starts the tail; EXCEPT:
                #   - #1658 has 2 consecutive verdict lines at the end (start at first of consecutive tail)
                #   - #1393 has a mid-block verdict followed by a second Matn line ('قال: وأبق...') and a second verdict!
                #   - #81 has 12 inline clause verdicts throughout the Matn!
                # Strategy: Walk backwards from last verdict index to group consecutive tail verdict lines.
                # Lines AFTER the tail verdict are post-verdict notes (e.g., #456 'قلت: بل هو...', #2039 '(قلت): تقدم...', #1533 'نعوذ بالله...').
                last_v = verdict_indices[-1]
                tail_v_start = last_v
                while tail_v_start > 0 and (tail_v_start - 1) in verdict_indices:
                    tail_v_start -= 1

                for idx, (lp, lt) in enumerate(raw_lines):
                    if idx >= tail_v_start:
                        if idx in verdict_indices:
                            verdict_parts.append(lt)
                        else:
                            # Continuation line of verdict or post-verdict note
                            editorial_notes.append(lt)
                    elif idx in verdict_indices:
                        # Mid-block inline verdict (#81 clause grades, #1393 first clause grade)
                        verdict_parts.append(lt)
                    else:
                        matn_line_pairs.append((lp, lt))
            else:
                matn_line_pairs = raw_lines

            # Re-attach displaced verdict of #1460 from p704!
            if n1 == 1460 and displaced_verdict_1460 and not verdict_parts:
                verdict_parts.append(displaced_verdict_1460)

            # Separate Haythami '(قلت):' editorial lines from matn_line_pairs while preserving supplied wordings
            clean_matn_lines: list[str] = []
            for idx_m, (lp, lt) in enumerate(matn_line_pairs):
                # Check Al-Albani supplied wording first (#613, #658, #965)
                m_sup = ALBANI_SUPPLIED_WORDING_RE.match(lt)
                if m_sup:
                    supplied_tail = m_sup.group(1).strip()
                    editorial_notes.append(lt)
                    # Keep the actual quoted prophetic wording (if on this line; if on next line, next line stays!)
                    if supplied_tail and ('"' in supplied_tail or "«" in supplied_tail):
                        clean_matn_lines.append(supplied_tail.rstrip("]").strip())
                    continue

                # Pure Haythami editorial line '(قلت): ...' or 'وفي الباب حديث آخر عنه...'
                if HAYTHAMI_EDITORIAL_START_RE.match(lt):
                    # Preserve inline '(قلت): فذكر نحوه' inside #213 so stub detector sees it, otherwise move to note
                    editorial_notes.append(lt)
                    continue

                # Inline trailing '(قلت): فذكر نحوه.' attached to end of a Matn line (#213)
                m_inl_q = re.search(r"\s+(\(\s*قلت\s*\)\s*[:،]?\s*.*)$", lt)
                if m_inl_q:
                    before_q = lt[: m_inl_q.start()].strip()
                    editorial_notes.append(m_inl_q.group(1).strip())
                    if before_q:
                        clean_matn_lines.append(before_q)
                    continue

                clean_matn_lines.append(lt)

            # Collect union of footnote numbers defined on this hadith's pages
            blk_fn_nums: set[int] = set()
            for pp in blk["pages"]:
                blk_fn_nums |= page_fn_nums.get(pp, set())

            # Clean footnote markers across joined Matn (preserving multi-line Quranic ﴿...﴾!)
            raw_first_line = clean_matn_lines[0] if clean_matn_lines else ""
            joined_for_fn = "\n".join(clean_matn_lines)
            joined_no_fn, ref_fn_nums = _strip_footnote_markers_preserving_quran(
                joined_for_fn, blk_fn_nums
            )
            joined_no_fn = _strip_unbalanced_mustadrak_closing_bracket(
                joined_no_fn, is_mustadrak=is_must
            )
            cleaned_lines_for_speaker = [ln.strip() for ln in joined_no_fn.splitlines() if ln.strip()]

            # Extract speaker / Sahabi & strip leading speaker intro cleanly
            first_unvoc_check = (
                strip_diacritics(cleaned_lines_for_speaker[0]).translate(ARABIC_CHAR_MAP)
                if cleaned_lines_for_speaker
                else ""
            )
            is_continuation = bool(INHERIT_TARIQ_UNVOC_RE.match(first_unvoc_check))
            sahabi, matn_orig = _extract_mawarid_speaker_and_matn(
                cleaned_lines_for_speaker, prev_sahabi=prev_sahabi
            )

            # Final tidy on unbalanced trailing Mustadrak ']' after speaker strip
            matn_orig = _strip_unbalanced_mustadrak_closing_bracket(
                matn_orig, is_mustadrak=is_must
            )

            # Build verdict text & classify grade
            # When a long hadith has multiple inline clause verdicts (#81), classify using the
            # concluding verdict while preserving all clause verdicts in grade_note_ar!
            verdict_primary = " | ".join(verdict_parts).strip()
            verdict_primary, v_fn_nums = _strip_footnote_markers_preserving_quran(
                verdict_primary, blk_fn_nums
            )
            classify_src = verdict_parts[-1] if len(verdict_parts) >= 3 else verdict_primary
            classify_src, _ = _strip_footnote_markers_preserving_quran(classify_src, blk_fn_nums)
            grade_tier, auth_by, _ = classify_albani_verdict(
                classify_src, prev_grade=prev_grade
            )
            _, _, base_note = classify_albani_verdict(
                verdict_primary, prev_grade=prev_grade
            )

            # Assemble rich grade_note_ar (Al-Albani verdict + Mawarid/Ihsan ref + Haythami notes)
            note_chunks: list[str] = []
            if base_note:
                note_chunks.append(base_note)
            if n2:
                src_lbl = "الإحسان (مستدرك على الموارد)" if is_must else "الموارد"
                note_chunks.append(f"[{src_lbl}: {n2}]")
            if editorial_notes:
                ed_clean, _ = _strip_footnote_markers_preserving_quran(
                    " | ".join(editorial_notes), blk_fn_nums
                )
                if ed_clean:
                    note_chunks.append(ed_clean)
            grade_note_ar = " | ".join(note_chunks)

            # Attach referenced page footnotes to raw_footnote (compact, clean)
            fn_snippets: list[str] = []
            seen_fn_keys: set[tuple[int, int]] = set()
            for fn_n in ref_fn_nums + v_fn_nums:
                for pp in blk["pages"]:
                    k = (pp, fn_n)
                    if k in fn_map and k not in seen_fn_keys:
                        seen_fn_keys.add(k)
                        fn_snippets.append(f"({fn_n}) {fn_map[k]}")
                        break
            raw_fn_str = " | ".join(fn_snippets)[:600]

            # Pure pointer-stub folding (only when no substantive Matn/Ziyadah exists!)
            if items and _is_pure_pointer_stub(matn_orig, raw_first_line, editorial_notes):
                items[-1].internal_takhrij.append(
                    {
                        "vol": blk["vol"],
                        "page_num": blk["page_num"],
                        "hadith_num": str(n1),
                        "chapter_ar": blk["chapter_ar"],
                        "grade_tier": grade_tier,
                        "narration_type": prev_narration_type,
                        "mawarid_num": n2,
                        "sahabi_name": sahabi,
                        "stub_note": "متابعة وجيزة (مثله/نحوه)",
                    }
                )
                if sahabi:
                    prev_sahabi = sahabi
                prev_grade = grade_tier
                continue

            # Narration type classification
            # Also treat 'فذكر نحوه؛ إلا أنه قال...' / 'فذكر نحوه. "لعن الله..."' continuations of a Marfu hadith as Marfu!
            is_marfu_cont = (
                is_continuation
                or bool(re.search(r"فذكر\s+(?:نحوه|مثله|باسناده)", normalize_ar(matn_orig)))
            ) and prev_narration_type in ("marfu", "qudsi")
            ntype = _classify_mawarid_narration_type(
                matn_orig,
                verdict_primary,
                is_continuation_of_marfu=is_marfu_cont,
            )

            item = self.make_item(
                hadith_num=str(n1),
                vol=blk["vol"],
                page_num=blk["page_num"],
                chapter_ar=blk["chapter_ar"],
                sahabi_name=sahabi,
                matn_original=matn_orig,
                grade_tier=grade_tier,
                grade_authenticated_by=auth_by,
                grade_weakened_list=[],
                grade_note_ar=grade_note_ar,
                narration_type=ntype,
                is_ahmad_only_in_majma=False,
                drop_reason="",
                raw_footnote=raw_fn_str,
            )
            items.append(item)

            if sahabi:
                prev_sahabi = sahabi
            prev_grade = grade_tier
            prev_narration_type = ntype

        return items
