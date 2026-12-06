"""Isolated Stage A parser for Sunan Abi Dawud (turath_id=117359, rank 03).

Edition: Dar al-Risalah al-Alamiyyah (edited by Shu'ayb al-Arna'ut & Muhammad Kamil Qarah Balali, 2009).
Relies on p_risalah_base.py for Wave-2 footnote splitting, multi-page stitching, and Arna'ut grading.

Key empirical adaptations documented in 03_117359_abudawud_structure_report.md:
  - Skips 132 intro/non_author pages + 24 per-volume cover/copyright pages (pg 1..4 of vols 2..7).
  - Strips 176 printed dot-filler pages ('. . . . .').
  - Repairs 253 broken Turath markers `(¬<span data-type="title">N).` -> `(^N).\n<span...>`.
  - Handles all numbering anomalies: standard 'N -', 18 no-dash 'N حدثنا', 31 slash sub-numbers
    ('1245/1'..), 4 span-swallowed numbers ('2512, 4102, 4107, 4111'), split-line '#5220',
    stray diacritics on digits ('ْ3554', 'ْ3746', '5ِ314'), alif-OCR typos ('114 ا', '812 ا'),
    inline hadith starts, and monotonic sequential repair of ~29 Turath OCR digit typos.
  - Separates Imam Abu Dawud's trailing remarks ('قال أبو داود: ...') from matn_original BEFORE
    footnote attribution, keeping the hadith's own verdict footnote distinct from remarks' footnotes,
    while preserving Abu Dawud's own opening/Tahwil isnads ('قال أبو داود: وحدثنا...').
  - Exploits Dar al-Risalah's 'Newline-Before-Sahabi' formatting (75% of all hadiths) + Tahwil ('ح')
    + 'بهذا الإسناد / بإسناده ومعناه' Ziyadah inheritance + Athar/Maqtu' chain-end stripper.
  - Folds pure secondary-chain pointers ('بمثله / نحوه / بهذا الإسناد / بهذا المعنى') into the
    immediately preceding accepted hadith's internal_takhrij without losing any Ziyadah.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re

from scripts.pipeline.base_parser import BaseBookParser
from scripts.pipeline.book_gate_runner import register_parser
from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    ISNAD_LEAK_RE,
    TAHWIL_RE,
    clean_raw_markup,
    expand_islamic_ligatures,
    extract_sahabi_and_matn,
    normalize_ar,
    strip_diacritics,
)
from scripts.pipeline.common_models import NarrationType, RawExtractedItem
from scripts.pipeline.parsers.p_risalah_base import (
    ArnautVerdict,
    classify_arnaut_verdict,
    extract_page_markers_from_text,
    is_risalah_cover_page,
    split_risalah_page,
    stitch_risalah_footnotes,
    strip_body_footnote_markers,
)

# Inline HTML title spans & Turath broken-marker repair: (¬<span ...>١). -> (^١).\n<span ...>
BROKEN_CARET_SPAN_RE = re.compile(
    r"\(¬\s*(<span\b[^>]*>)\s*([٠-٩0-9]{1,2})\)\s*(\.?)\s*", re.IGNORECASE
)
TITLE_SPAN_FULL_RE = re.compile(
    r'<span\s+data-type="title"([^>]*)>(.*?)</span>(\s*\(\^[٠-٩0-9]{1,2}\)\s*\.?)?',
    re.DOTALL | re.IGNORECASE,
)
DATA_LEVEL_RE = re.compile(r'data-level="(\d+)"', re.IGNORECASE)
SWALLOWED_NUM_SPAN_RE = re.compile(r"([٠-٩0-9]{1,5})\s*</span>\s*([-–—])", re.IGNORECASE)
SPLIT_LINE_NUM_DASH_RE = re.compile(r"</span>\s*([٠-٩0-9]{1,5})\s*\n+\s*([-–—])\s*", re.IGNORECASE)
LEADING_DIGIT_DIAC_RE = re.compile(r"(?m)^([ \t]*)[\u064B-\u065F\u0670]+([٠-٩0-9]+)")
INNER_DIGIT_DIAC_RE = re.compile(r"(?m)^([ \t]*[٠-٩0-9]+)[\u064B-\u065F\u0670]+([٠-٩0-9]+\s*[-–—])")

# Inline hadith starts on same line after sentence end / footnote marker (e.g. '... (^١). ٢٤٤٤ - حدَّثنا')
INLINE_HADITH_SPLIT_RE = re.compile(
    r"([\.\)\"»؟!])\s+([٠-٩0-9]{1,5}\s*[-–—]\s*"
    r"(?:ح[\u064B-\u065F]*د[\u064B-\u065F]*ث|أ[\u064B-\u065F]*خ[\u064B-\u065F]*ب|أ[\u064B-\u065F]*ن[\u064B-\u065F]*ب|"
    r"ع[\u064B-\u065F]*ن\s|ق[\u064B-\u065F]*ال\s|س[\u064B-\u065F]*م[\u064B-\u065F]*ع[\u064B-\u065F]*ت\s))"
)

# Line-level hadith header matchers
SLASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*/\s*([٠-٩0-9]{1,2})\s*[-–—]\s*(.*)$")
MARGINAL_M_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*(م)\s*[-–—]\s*(.*)$")
DASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$")
ALIF_OCR_NUM_LINE_RE = re.compile(r"^\s*([٠-٩]{2,3})\s+ا\s*[-–—]\s*(.*)$")
NODASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s+(.*)$")

ISNAD_STARTER_NORM_RE = re.compile(
    r"^(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|انباني|وحدثنا|واخبرنا|سمعت|عن |قال )"
)
CHAPTER_TITLE_NORM_RE = re.compile(r"^(?:باب\b|كتاب\b|ابواب\b|تفريع\b|اول كتاب\b)")

# Trailing Imam Abu Dawud & transmitter remarks (NEVER matches Caliph 'قال أبو بكر:'!)
# Also matches bracketed '[قال أبو داود: ...]' (#2337) and 'قال أبو داود في حديث وكيع:'
ABUDAWUD_REMARK_LINE_UNVOC_RE = re.compile(
    r"(?m)^\[?(?:و\s*)?قال\s+(?:ابو\s+داود(?:\s+[^\n:]{1,35})?|ابو\s+علي(?:\s+اللولوي)?|"
    r"ابو\s+بكر\s+(?:بن\s+داسه|بن\s+ابي\s+داود)|ابو\s+سعيد\s+ابن\s+الاعرابي|"
    r"ابن\s+الاعرابي|ابن\s+داسه)\s*:"
)
ABUDAWUD_REMARK_INLINE_UNVOC_RE = re.compile(
    r"(?:[\.\!\؟\"»\)]\s+)(و?\s*قال\s+ابو\s+داود(?:\s+[^\n:\-]{1,30})?\s*:)"
)
# Exclude Abu Dawud's OWN Tahwil/opening isnads from being stripped as trailing commentary!
ABUDAWUD_ISNAD_INTRO_UNVOC_RE = re.compile(
    r"^(?:و\s*)?قال\s+ابو\s+داود\s*:\s*"
    r"(?:و?(?:حدثن[اي]|اخبرن[اي]|انبان[اي])|واما\s+[^\n]{2,40}فحدثنا|"
    r"وقرات\s+في\s+كتاب|قرات\s+في\s+كتاب|كتب\s+الي)"
)
LEADING_COMPILER_ISNAD_PREFIX_RE = re.compile(
    r"^(?:و\s*)?(?:قال\s+ابو\s+داود\s*:\s*(?:واما\s+[^\n،]{2,40}،?\s*ف)?|"
    r"قال\s+ابو\s+سعيد\s+ابن\s+الاعرابي[،,:\s]+)"
)

# Chain-pointer with Ziyadah (inherits Sahabi & marfu from preceding hadith in same chapter!)
CHAIN_POINTER_ZIYADAH_UNVOC_RE = re.compile(
    r"^(?:(?:(?:حدثن[اي]|حدثثا|حاثنا|حد\s+ثنا|حدثت|قرات\s+علي|قري\s+علي|اخبرن[اي]|انبان[اي]|وحدثن[اي]|واخبرن[اي]|قال\s*:?\s*حدثن[اي])[^\n]*?)?"
    r"(?:وبهذا\s+الاسناد|بهذا\s+الاسناد|في\s+هذا\s+الاسناد|بمثل\s+هذا\s+الاسناد|باسناده(?:\s+بلا\s+اخبار)?(?:\s+ومعناه|\s+ونحوه|\s+في\s+هذا\s+الحديث|\s+بهذا)?|"
    r"باسناد\s+[^\n،:]{2,30}(?:\s+ومعناه)?|"
    r"بهذا\s+الحديث(?:\s+بمعناه)?|في\s+هذا\s+الحديث|في\s+هذه\s+القصه|فذكر\s+هذا\s+الحديث\s+باسناده)"
    r"(?:\s*[،,\.]?\s*(?:ومعناه|بمعناه|ونحوه|نحوه|بهذا|بمثله|مثله))?)"
    r"\s*[،,\.:؛\-\n]*\s*"
    r"((?:قال(?:\s+فيه|\s+في\s+[^\n:]{2,25})?|قالت|وقال(?:\s+في\s+اخره)?|فقيل|فقال|زاد(?:\s+[^\n:]{1,20})?|وزاد|الا\s+انه|غير\s+انه|ان\s+رسول|ان\s+النبي|فكان|فكانت|وكانت|فرفع|توضا|فتوضا|ومسح|ليس\s+فيه|:|\").*)$",
    re.DOTALL,
)

# Pure secondary-chain ref-only stubs (folded into preceding hadith's internal_takhrij)
REF_ONLY_END_RE = re.compile(
    r"(?:(?:بمثله|مثله|نحوه|بنحوه|بمعناه|بهذا\s+المعني|بمعناه\s+واسناده|"
    r"بهذا\s+الاسناد|بهذا\s+الحديث|بهذا\s+الخبر|باسناده\s+ومعناه|باسناده\s+ونحوه|"
    r"باسناده\s+مثله|باسناده\s+نحوه|نحو\s+هذا|مثل\s+هذا|بمثل\s+حديث|بنحو\s+حديث|"
    r"بمعني\s+حديث|بمعني\s+هذا|بهذه\s+القصه|بقصه\s+[^\s]{2,20}|نحو\s+حديث|مثل\s+حديث|"
    r"بهذا|بمعناه\s+سواء|نحوه\s+سواء|فذكر\s+الحديث|وساق\s+الحديث|"
    r"عن\s+النبي\s+صلي\s+الله\s+عليه\s+وسلم|عن\s+رسول\s+الله\s+صلي\s+الله\s+عليه\s+وسلم)"
    r"(?:\s+(?:مختصرا|سواء|مرسلا|موقوفا|ولم\s+يرفعه|اتم\s+منه))?)\s*$"
)
ZIYADAH_IN_STUB_RE = re.compile(
    r"(?:غير\s+انه|الا\s+انه|الا\s+ان|وزاد|زاد\s+فيه|وزادت|وقال\s+فيه|وفيه\s*:|قال\s*:|فقال\s*:|"
    r"ولفظه|قالت\s*:|ليس\s+فيه\s+ذكر)"
)

# Qudsi & Prophetic anchors (applied AFTER expand_islamic_ligatures so ﷿/﵎/﷾ match!)
QUDSI_UNVOC_RE = re.compile(
    r"(?:يرويه\s+عن\s+ربه|فيما\s+يروي\s+عن\s+الله|فيما\s+يرويه\s+عن\s+ربه|"
    r"(?:قال|يقول)\s+الله\s+(?:تعالي|عز\s+وجل|تبارك\s+وتعالي|سبحانه\s+وتعالي)(?![\-–—:،«\"\s]*﴿)|"
    r"قال\s+ربكم\b)"
)
PROPHET_ANCHOR_NORM_RE = re.compile(
    r"(?:رسول\s+الله|النبي|صلي\s+الله\s+عليه\s+وسلم|نبي\s+الله|يرفعه)"
)
KNOWN_TABIIN_SPEAKER_RE = re.compile(
    r"^(?:سفيان|ابراهيم|الشعبي|الحسن|عطاء|مجاهد|قتاده|الزهري|ابن سيرين|مسروق|"
    r"علقمه|الاسود|سعيد بن جبير|سعيد بن المسيب|طاوس|مكحول|عمر بن عبد العزيز|"
    r"مالك|الاوزاعي|الشافعي|احمد|ابو حنيفه|شريح|ابن شهاب|نافع|عكرمه|القاسم|"
    r"عبيد الله بن عبد الله|سالم|عامر|يحيي بن ابي كثير|ابو قلابه|ابو العاليه|"
    r"ربيعه|معمر|شعبه|وكيع|سعيد بن عبد العزيز|ميمون بن مهران|الوليد|عروه)\b"
)
SAHABI_SUBJECT_IN_MATN_RE = re.compile(
    r"(?:\b[وفبلك]?(?:ابن عباس|ابن عمر|ابن عمرو|ابن مسعود|عمر بن الخطاب|ابو بكر|ابي بكر|"
    r"عثمان|عائشه|ام سلمه|انس بن مالك|بلال|ابي هريره|ابو هريره|جابر بن عبد الله|"
    r"ابي سعيد|حذيفه|معاذ|زيد بن ثابت|علي بن ابي طالب|سعد بن ابي وقاص|ابي ذر|"
    r"ابي موسي|ابي الدرداء|ابن الزبير|معاويه|عقبه بن عامر|ام عطيه|اسماء)\b|"
    r"قال\s+عبد\s+الله\b|قال\s+عمر\b|قال\s+علي\b)"
)

# Dar al-Risalah Newline-Before-Sahabi line opener (strict \b before ان/عن to prevent splitting 'عمران'/'رمضان'!)
SAHABI_LINE_START_UNVOC_RE = re.compile(
    r"^(?:و\s*)?(?:انه\s+سمع|انها\s+سمعت|انه\s+راي|انها\s+رات|عن|ان|سمعت|حدثتن[اي]|حدثن[اي]|اخبرتن[اي]|اخبرن[اي]|"
    r"قال|قالت|شهدت|اتيت|رايت|سالت|خطبنا|خطب)\s+"
    r"([^\n،:؛\"\(\-]{2,55}?)"
    r"(?=(?:\s*[\uFD41-\uFD45\uFD4D]|\s+رضي\s+الله\s+عن(?:ه|ها|هما|هم|هن))?"
    r"(?:\s*[-–—\(][^\n]{1,40}[-–—\)])?"
    r"\s*(?:،\s*)?(?::|\bقال\b|\bقالت\b|\bيقول\b|\bتقول\b|\bان\s|\bانه\s|\bانها\s|\bانهما\s|\bعن\s+(?:النبي|رسول\s+الله)|"
    r"\bيحدث|\bتحدث|\bسمع\s|\bسمعت\s|\bراي\s|\bرايت\s|\bكان\s|\bكانت\s|\bصلي\s|\bصلت\s|\bنهي\s|\bامر\s|\bسئل\s|\bسئلت\s|"
    r"\bسال\s|\bسالت\s|\bدخل\s|\bدخلت\s|\bخرج\s|\bخرجت\s|\bاتي\s|\bاتت\s|\bاتيت\s|\bجاء\s|\bجاءت\s|\bقدم\s|\bقدمت\s|"
    r"\bتوضا\s|\bجلبت\s|\bكنت\s|\bكنا\s|\bاخبر\s|\bاخبرت\s|\bاخبرته|\bحدثه|\bحدثها|\bارسل\s|\bارسلت\s|\bبعث\s|\bبعثت\s|"
    r"\bبمعني|\bبهذا|\bبمثله|\bنحوه|\bبنحوه|\bمثله|\bيرفعه|\bيبكي|\bفي\s+حديث|\bقيل\s+له))"
)

ISNAD_ONLY_LINE_NORM_RE = re.compile(
    r"^(?:حدثنا|حدثني|حدثثا|حاثنا|حد\s+ثنا|حدثت\b|حدثناه|اخبرنا|اخبرني|انبانا|انباني|"
    r"وحدثنا|واخبرنا|قرات\s+علي|قري\s+علي|وقرات\s+في\s+كتاب|قرات\s+في\s+كتاب|كتب\s+الي|"
    r"عن\s|سمعت\s+\S+\s+يحدث|وسمعت\s+\S+\s+يحدث)"
)
PURE_ISNAD_TAIL_LINE_NORM_RE = re.compile(r"^(?:عن\s+[^\.\":]{2,65})$")

# Non-Sahabi topics/words that must NEVER be accepted as a speaker name
NON_SAHABI_WORDS_RE = re.compile(
    r"^(?:النبي|رسول الله|نبي الله|الله|ربه|صلاه|صيام|زكاه|حج|وضوء|غسل|نكاح|طلاق|بيع|"
    r"التمر|الزبيب|قوله|حديث|حديث ابي|باب|شيء|رجلين|الناس|اهل الجاهليه|ما |ان |لا |"
    r"الجمعه|العيد|الوتر|القنوت|الاذان|الاقامه|الطهاره|الماء|الدعاء|الصلاه|الزكاه|الصوم)$"
)
NON_SAHABI_VERB_IN_NAME_RE = re.compile(
    r"\b(?:اختصما|يستشئمون|يكرهان|يروي|يقولون|كانا|كانوا|انهما|انهم|سالت|فسالنا|فاعجبني|فقلت)\b"
)
# Action verbs immediately before 'رسول الله / النبي' that belong INSIDE matn_original
LEADING_PROPHET_ACTION_VERB_RE = re.compile(
    r"(?:^|[\s،,:؛])((?:و|ف)?(?:نهي|نهانا|امر|امرنا|صلي|دخل|خرج|جاء|اتي|اتانا|قال|كان|سمعت|رايت|"
    r"سالت|خطب|قضي|بعث|توضا|مسح|قرا|رفع|سجد|ركع|دعا|استسقي|صام|افطر|حج|اعتمر|طاف|رمي|ذبح|نحر|"
    r"سئل|سلم|ضرب|اخذ|اعطي|بعثنا|خرجنا|صلينا|كنا مع|اتيت|شهدت|قدم|نزل|كان بين|لعن|حرم|احل|رخص|"
    r"فرض|سن|علمنا|ارانا|حدثنا|اخبرنا))\s+$"
)


def _map_clean_pos_to_orig(orig: str, target_clean_idx: int, *, include_diac: bool = False) -> int:
    diac_re = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u200B-\u200F\uFEFF]")
    clean_pos = 0
    i = 0
    n = len(orig)
    while i < n and clean_pos < target_clean_idx:
        if not diac_re.match(orig[i]):
            clean_pos += 1
        i += 1
    if include_diac:
        while i < n and diac_re.match(orig[i]):
            i += 1
    return i


def _clean_sahabi(name: str) -> str:
    s = clean_raw_markup(name, preserve_newlines=False)
    s = re.sub(r"[\uFD40-\uFDFF]", "", s)
    s = re.sub(r"\s*رض[يى]\s+الله\s+عن(?:ه|ها|هما|هم|هن)\s*", "", s)
    s = re.sub(r"\s*[-–—]\s*(?:يعني|وهو|وهي|قال|رجل)[^-–—]*$", "", s)
    s = re.sub(r"\s+", " ", s).strip(" ،,:؛.-ـ«»\"'()[]")
    s = re.sub(
        r"\s+(?:عن|أن|أَنَّ)\s+(?:النَّ?بِ?يِّ?|رَ?سُ?ولِ?\s+اللَّ?هِ?).*$", "", s
    ).strip(" ،,:؛.-ـ")
    # Strip trailing non-name contextual phrases like 'في هذا الخبر' / 'عن هذا القول'
    s = re.sub(r"\s+(?:في\s+هذا\s+(?:الخبر|الحديث)|عن\s+هذا\s+القول)\s*$", "", s).strip(" ،,:؛.-ـ")
    # If a two-link chain like 'أبي صالح عن أبي هريرة' or 'نافع عن ابن عمر' was captured,
    # take the final narrator after the last ' عن ' unless it's a relative pronoun ('أبيه'/'جده'/'أمه')!
    if " عن " in strip_diacritics(s):
        parts = re.split(r"\s+ع[\u064B-\u065F]*ن[\u064B-\u065F]*\s+", s)
        tail = parts[-1].strip(" ،,:؛.-ـ")
        tail_norm = normalize_ar(tail)
        if tail and not re.match(r"^(?:ابيه|امه|جده|عمه|خاله|اخيه|اخته|امرأته|امراته|هذا)\b", tail_norm):
            s = tail
    sn = normalize_ar(s)
    if not sn or len(sn) < 2:
        return ""
    if NON_SAHABI_WORDS_RE.match(sn) or NON_SAHABI_VERB_IN_NAME_RE.search(sn):
        return ""
    if re.match(r"^(?:صلاه|صيام|التمر|حديث|حديثا|رجلين|الناس|ان اهل)\b", sn):
        return ""
    return s[:80]


def _separate_abudawud_remarks_lines(
    line_records: list[tuple[int, str]],
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Split a hadith's (page_idx, line) list into (body_lines, remark_lines).

    Strictly preserves Abu Dawud's OWN opening/Tahwil isnads ('قال أبو داود: وحدثنا...',
    'قال أبو داود: وأما ... فحدثنا...') when at line 0 or immediately after '(ح)', while
    separating trailing post-matn critiques like '#228 قال أبو داود: حدثنا الحسن... سمعت يزيد يقول: هذا الحديث وهم'!
    """
    if not line_records:
        return [], []

    for idx, (p_idx, ln) in enumerate(line_records):
        unvoc = strip_diacritics(ln).translate(ARABIC_CHAR_MAP).strip()

        # Check line-start 'قال أبو داود: ...'
        if ABUDAWUD_REMARK_LINE_UNVOC_RE.match(unvoc):
            # Never split if it's line 0 (whole block starts with compiler intro)
            if idx == 0:
                continue
            # Check if preceding line ended with '(ح)' or 'ح' (Tahwil -> #714!)
            prev_unvoc = strip_diacritics(line_records[idx - 1][1]).translate(ARABIC_CHAR_MAP).strip()
            if re.search(r"(?:\(\s*ح\s*\)|[\s،\.]ح)\s*$", prev_unvoc):
                continue
            # Ensure at least 3 words remain before the remark
            before_text = "\n".join(x[1] for x in line_records[:idx])
            if len(normalize_ar(before_text).split()) >= 3:
                return line_records[:idx], line_records[idx:]

        # Check inline post-sentence 'قال أبو داود:' inside this line
        m_inl = ABUDAWUD_REMARK_INLINE_UNVOC_RE.search(unvoc)
        if m_inl:
            rem_part = unvoc[m_inl.start(1) :]
            if not ABUDAWUD_ISNAD_INTRO_UNVOC_RE.match(rem_part):
                orig_cut = _map_clean_pos_to_orig(ln, m_inl.start(1))
                before_ln = ln[:orig_cut].rstrip(" \t-ـ")
                after_ln = ln[orig_cut:].strip()
                before_all = line_records[:idx] + ([(p_idx, before_ln)] if before_ln else [])
                before_text = "\n".join(x[1] for x in before_all)
                if len(normalize_ar(before_text).split()) >= 3:
                    remark_all = [(p_idx, after_ln)] + line_records[idx + 1 :]
                    return before_all, remark_all

    return line_records, []


def _extract_athar_chain_end(working: str) -> tuple[str, str] | None:
    """Fallback isnad stripper for Mawquf/Maqtu' Athar with no Prophet anchor."""
    unvoc = strip_diacritics(working).translate(ARABIC_CHAR_MAP)
    # Pattern 1: "... قال: قال <SPEAKER>:" or "... قال: كان <SPEAKER> يقول:"
    m_qq = re.search(
        r"(?:قال|قالت|قالا)\s*:\s*(?:قال|قالت|كان|كانت)\s+"
        r"([^\n،:؛\"«\-]{2,42}?)"
        r"(?:\s*[-–—\(][^\n]{1,35}[-–—\)])?"
        r"\s*(?::|يقول\s*:|تقول\s*:|يحدث\b|ينكر\b)",
        unvoc[:380],
    )
    if m_qq:
        sah = _clean_sahabi(
            working[
                _map_clean_pos_to_orig(working, m_qq.start(1)) : _map_clean_pos_to_orig(
                    working, m_qq.end(1), include_diac=True
                )
            ]
        )
        cut_at = _map_clean_pos_to_orig(working, m_qq.start(1))
        # Slice right after the speaker name (or keep 'قال:'/'كان' context cleanly)
        end_at = _map_clean_pos_to_orig(working, m_qq.end(1), include_diac=True)
        cand = working[end_at:].lstrip(" ،,:؛.-ـ\n")
        # Strip optional '-يعني ابن عبد العزيز-' right after speaker
        cand = re.sub(r"^[-–—]\s*يعني[^-–—]{1,35}[-–—]\s*:?\s*", "", cand).lstrip(" ،,:؛.-ـ\n")
        if sah and len(normalize_ar(cand).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(cand)[:80]):
            return sah, cand

    # Pattern 2: Last "(عن|أن|حدثنا|حدثني|أخبرنا|أخبرني|سمعت) <SPEAKER> (قال|أنه|كان|يقول|:|...)"
    # Stop scanning once a real matn verb/quote begins!
    matn_stop = re.search(
        r"(?:[\"«﴿]|قال\s*:\s*(?:رايت|قدمت|دخلت|كتبت|قلت|كان|كنا|لا باس|انما|يعني)|"
        r"انه\s+كان|انها\s+كانت|ان\s+[^\s]{2,25}\s+(?:كان|كانت|اراهم|صلي|يلبس|يقرا))",
        unvoc,
    )
    limit = matn_stop.end() if matn_stop and matn_stop.start() < 420 else min(len(unvoc), 420)
    win = unvoc[:limit]
    matches = list(
        re.finditer(
            r"(?:^|[\s،,:؛])(?:عن|ان|حدثن[اي]|اخبرن[اي]|سمعت|انه\s+سمع)\s+"
            r"((?:(?!\s(?:عن|حدثن[اي]|اخبرن[اي])\s)[^\n،:؛\"«\-]){2,45}?)"
            r"(?:\s*[-–—\(][^\n]{1,35}[-–—\)])?"
            r"(?=\s*(?:،\s*)?(?::|قال\b|قالت\b|يقول\b|تقول\b|انه\b|انها\b|كان\b|كانت\b|"
            r"اراهم\b|رايت\b|قدمت\b|دخلت\b|كتبت\b|قلت\b|سالت\b|صلي\b|يلبس\b|يقرا\b|ينكر\b))",
            win,
        )
    )
    if matches:
        lm = matches[-1]
        sah = _clean_sahabi(
            working[
                _map_clean_pos_to_orig(working, lm.start(1)) : _map_clean_pos_to_orig(
                    working, lm.end(1), include_diac=True
                )
            ]
        )
        end_at = _map_clean_pos_to_orig(working, lm.end(1), include_diac=True)
        cand = working[end_at:].lstrip(" ،,:؛.-ـ\n")
        cand = re.sub(r"^[-–—]\s*يعني[^-–—]{1,35}[-–—]\s*[:,،]?\s*", "", cand).lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(cand).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(cand)[:80]):
            return sah, cand

    # Pattern 3: Short bare isnad followed directly by 'قال: <short quote/gloss>' (e.g. #4030, #4266, #5001)
    m_bare = re.search(
        r"(?:حدثن[اي]|اخبرن[اي]|عن)\s+([^\n،:؛\"«\-]{2,40}?)\s*[،,]?\s*(قال\s*:?\s*[\"«]?.*)$",
        unvoc,
        re.DOTALL,
    )
    if m_bare:
        # Use LAST match of narrator before the quote/statement
        last_n = list(
            re.finditer(
                r"(?:حدثن[اي]|اخبرن[اي]|عن)\s+((?:(?!\s(?:حدثن[اي]|اخبرن[اي]|عن)\s)[^\n،:؛\"«\-]){2,40}?)\s*[،,]?\s*(?=قال\b|قالت\b|كان\b|ليس\b)",
                unvoc[:300],
            )
        )
        if last_n:
            lm = last_n[-1]
            sah = _clean_sahabi(
                working[
                    _map_clean_pos_to_orig(working, lm.start(1)) : _map_clean_pos_to_orig(
                        working, lm.end(1), include_diac=True
                    )
                ]
            )
            end_at = _map_clean_pos_to_orig(working, lm.end(1), include_diac=True)
            cand = working[end_at:].lstrip(" ،,:؛.-ـ\n")
            if len(normalize_ar(cand).split()) >= 2 and not ISNAD_LEAK_RE.search(normalize_ar(cand)[:80]):
                return sah, cand
    return None


def _extract_abudawud_sahabi_and_matn(
    block_text: str,
    *,
    prev_sahabi: str = "",
    same_chapter_as_prev: bool = False,
) -> tuple[str, str, bool]:
    """Hybrid Dar al-Risalah isnad stripper.

    Returns (sahabi_name, matn_original, inherited_from_prev_chain).
    """
    text = block_text.strip()
    if not text:
        return "", "", False

    # Step 0: Strip leading compiler isnad opener ('قال أبو داود: وأما ... فحدثنا...', 'قال أبو سعيد ابن الأعرابي،')
    unvoc0 = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    m_lead = LEADING_COMPILER_ISNAD_PREFIX_RE.match(unvoc0)
    if m_lead:
        cut0 = _map_clean_pos_to_orig(text, m_lead.end())
        rest0 = text[cut0:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(rest0).split()) >= 4:
            text = rest0

    # Step 1: Handle Tahwil ('ح') — slice after the LAST 'ح' before Prophet/Matn anchor!
    unvoc_full = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    p_anchor = re.search(
        r"(?:ان|عن)\s+(?:رسول الله|النبي)\b|(?:قال|سمعت|رايت|كان|نهي|امر)\s+(?:رسول الله|النبي)\b|[\uFDFA\uFD4C]",
        unvoc_full,
    )
    tahwil_lim = p_anchor.start() if p_anchor else min(len(unvoc_full), 650)
    # Match both normal TAHWIL_RE and '(ح)\nقال أبو داود: وحدثنا...' (#714!)
    tahwils = list(
        re.finditer(
            r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)(?:[\s،.:؛\-\n]+(?:(?:قال\s+ابو\s+داود\s*:\s*)?و?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|ثنا|نا|قال\s+حدثن[اي]|قال\s+اخبرن[اي]|قال\s+وحدثن[اي])))\b",
            unvoc_full[:tahwil_lim],
        )
    )
    working = text
    if tahwils:
        cut_t = _map_clean_pos_to_orig(text, tahwils[-1].start(), include_diac=True)
        cand_after_h = text[cut_t:].lstrip(" \u064B\u064C\u064D\u064E\u064F\u0650\u0651\u0652\u0670،,:؛.-ـ\n")
        cand_after_h = re.sub(r"^(?:\(\s*ح\s*\)|ح)[\s،.:؛\-\n]*", "", cand_after_h)
        # Also strip 'قال أبو داود:' right after '(ح)' (#714!)
        u_h = strip_diacritics(cand_after_h).translate(ARABIC_CHAR_MAP)
        m_ad_h = LEADING_COMPILER_ISNAD_PREFIX_RE.match(u_h)
        if m_ad_h:
            cand_after_h = cand_after_h[_map_clean_pos_to_orig(cand_after_h, m_ad_h.end()) :].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(cand_after_h).split()) >= 4:
            working = cand_after_h

    # Step 1.5: Handle 'بهذا الإسناد / بإسناده ومعناه / بهذا الحديث' WITH Ziyadah (#123, #125, #144, #223...)
    w_unvoc_15 = strip_diacritics(working).translate(ARABIC_CHAR_MAP)
    m_cpz = CHAIN_POINTER_ZIYADAH_UNVOC_RE.match(w_unvoc_15)
    if m_cpz:
        cut_z = _map_clean_pos_to_orig(working, m_cpz.start(1))
        cand_z = working[cut_z:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(cand_z).split()) >= 2 and not ISNAD_LEAK_RE.search(normalize_ar(cand_z)[:80]):
            # Check if a specific Sahabi was named right before 'بهذا الحديث' (e.g., 'عن سهل بن سعد، في هذا الحديث')
            prefix_part = working[:cut_z]
            prefix_unvoc = strip_diacritics(prefix_part).translate(ARABIC_CHAR_MAP)
            m_pre_sah = re.search(
                r"\bعن\s+([^\n،:؛\-]{2,35}?)\s*[،,]?\s*(?:بهذا|في هذا|باسناده)",
                prefix_unvoc,
            )
            inh_sah = ""
            if m_pre_sah:
                cand_s = _clean_sahabi(
                    prefix_part[
                        _map_clean_pos_to_orig(prefix_part, m_pre_sah.start(1)) : _map_clean_pos_to_orig(
                            prefix_part, m_pre_sah.end(1), include_diac=True
                        )
                    ]
                )
                # Only treat as Sahabi if not obviously a Tabi'i narrator when prev_sahabi exists
                if cand_s and not KNOWN_TABIIN_SPEAKER_RE.match(normalize_ar(cand_s)):
                    inh_sah = cand_s
            if not inh_sah and same_chapter_as_prev and prev_sahabi:
                inh_sah = prev_sahabi
            return inh_sah, cand_z, True

    # Step 2: Dar al-Risalah Newline-Before-Sahabi golden path (75% of all hadiths!)
    lines = [ln.strip() for ln in working.splitlines() if ln.strip()]
    if len(lines) >= 2:
        l0_norm = normalize_ar(lines[0])
        if ISNAD_ONLY_LINE_NORM_RE.match(l0_norm):
            for idx in range(1, min(len(lines), 5)):
                ln = lines[idx]
                ln_norm = normalize_ar(ln)
                if (
                    idx + 1 < len(lines)
                    and PURE_ISNAD_TAIL_LINE_NORM_RE.match(ln_norm)
                    and not PROPHET_ANCHOR_NORM_RE.search(ln_norm)
                    and not re.search(r"\b(?:قال|قالت|يقول|تقول|سمعت|رايت|شهدت|دخلت|كنت|كنا)\b", ln_norm)
                ):
                    continue
                ln_unvoc = strip_diacritics(ln).translate(ARABIC_CHAR_MAP)
                m_sah = SAHABI_LINE_START_UNVOC_RE.match(ln_unvoc)
                if m_sah:
                    raw_speaker = ln[
                        _map_clean_pos_to_orig(ln, m_sah.start(1)) : _map_clean_pos_to_orig(
                            ln, m_sah.end(1), include_diac=True
                        )
                    ]
                    sahabi = _clean_sahabi(raw_speaker)
                    end_pos = _map_clean_pos_to_orig(ln, m_sah.end(1), include_diac=True)
                    rest_of_line = ln[end_pos:].lstrip(" ،,:؛.-ـ")
                    rest_of_line = re.sub(
                        r"^(?:[\uFD41-\uFD45\uFD4D]|"
                        r"ر[\u064B-\u065F]*ض[\u064B-\u065F]*[يى][\u064B-\u065F]*\s+"
                        r"ا?ل[\u064B-\u065F]*ل[\u064B-\u065F]*ه[\u064B-\u065F]*\s+"
                        r"ع[\u064B-\u065F]*ن[\u064B-\u065F]*(?:ه[\u064B-\u065F]*ا|ه[\u064B-\u065F]*م[\u064B-\u065F]*ا|ه[\u064B-\u065F]*م|ه[\u064B-\u065F]*ن|ه[\u064B-\u065F]*))\s*",
                        "",
                        rest_of_line,
                    ).lstrip(" ،,:؛.-ـ")
                    # Strip leading 'يقول:' / 'تقول:' left after 'أنه سمع جابرا يقول:' so Matn starts cleanly
                    # Wait: keeping 'يقول: نهانا رسول الله...' is fine, OR stripping 'يقول:' makes it even cleaner!
                    tail_lines = [rest_of_line] if rest_of_line else []
                    tail_lines.extend(lines[idx + 1 :])
                    candidate = "\n".join(tail_lines).strip()
                    cand_norm = normalize_ar(candidate)
                    if sahabi and len(cand_norm.split()) >= 3 and not ISNAD_LEAK_RE.search(cand_norm[:80]):
                        return sahabi, candidate, False
                break

    # Step 3: Standard extractor on working text (validate sahabi with _clean_sahabi!)
    sah, matn = extract_sahabi_and_matn(working)
    sah = _clean_sahabi(sah)
    matn_norm = normalize_ar(matn)

    # Guard: if common_arabic cut INSIDE a clause before 'رسول الله' (e.g. '#38 نهانا رسول الله' -> 'رسول الله')
    # or captured a bad topic word as sahabi (now blanked by _clean_sahabi), run Step 4 cleanly on `working`!
    clipped_before_prophet = bool(
        not sah and re.match(r"^(?:رسول\s+الله|النبي)\b", matn_norm) and len(matn) < len(working) - 10
    )

    if (not sah or clipped_before_prophet or ISNAD_LEAK_RE.search(matn_norm[:80])) and ISNAD_ONLY_LINE_NORM_RE.match(
        normalize_ar(working[:90])
    ):
        w_unvoc = strip_diacritics(working).translate(ARABIC_CHAR_MAP)
        # Find Prophet anchor, stopping BEFORE any matn-opening narration verb!
        m_prop = re.search(
            r"(?:ان|عن)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
            r"(?:قال|سمعت|رايت|كان|نهي|نهانا|امر|امرنا|صلي|دخل|خرج|خطب|سئل|قضي|بعث)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
            r"(?:رسول\s+الله|النبي)\s*[-–—\s]*[\uFDFA\uFD4C]",
            w_unvoc,
        )
        m_quote = re.search(r"[\"«]", w_unvoc)
        search_end = (
            m_prop.start()
            if m_prop
            else (m_quote.start() if m_quote and m_quote.start() < 450 else min(len(w_unvoc), 420))
        )
        # Never scan past a clear Matn-start verb like 'قالت: دخلت' / 'فسألناها' / 'سألت'
        m_matn_start = re.search(
            r"(?:قالت\s*:\s*دخلت|قال\s*:\s*(?:دخلت|خرجت|اتيت|قدمت|شهدت|رايت|كنت|كنا|بينما)|"
            r"فسالناها|سئلت\s+عن|سئل\s+عن)",
            w_unvoc[:search_end],
        )
        if m_matn_start:
            search_end = m_matn_start.start() + 6

        prefix_win = w_unvoc[:search_end]
        narr_matches = list(
            re.finditer(
                r"(?:^|[\s،,:؛])(?:انه\s+سمع|انها\s+سمعت|عن|ان|سمعت|حدثتن[اي]|حدثن[اي]|اخبرتن[اي]|اخبرن[اي]|حدثها|اخبرته)\s+"
                r"((?:(?!\s(?:عن|حدثن[اي]|اخبرن[اي])\s)[^\n،:؛\"«]){2,48}?)"
                r"(?=\s*(?:،|:|\bقال\b|\bقالت\b|\bيقول\b|\bتقول\b|\bان\b|\bانه\b|\bانها\b|"
                r"\bعن\b|\bسمع\b|\bسمعت\b|\bراي\b|\bرايت\b|\bسئل\b|\bسئلت\b|\bكان\b|\bكانت\b|$))",
                prefix_win,
            )
        )
        for lm in reversed(narr_matches):
            cand_sah = _clean_sahabi(
                working[
                    _map_clean_pos_to_orig(working, lm.start(1)) : _map_clean_pos_to_orig(
                        working, lm.end(1), include_diac=True
                    )
                ]
            )
            if not cand_sah:
                continue
            cut_at = _map_clean_pos_to_orig(working, lm.end(1), include_diac=True)
            cand_matn = working[cut_at:].lstrip(" ،,:؛.-ـ\n")
            cand_matn_norm = normalize_ar(cand_matn)
            if len(cand_matn_norm.split()) >= 3 and not ISNAD_LEAK_RE.search(cand_matn_norm[:80]):
                return cand_sah, cand_matn, False

        if m_prop:
            # Pull cut back to include an immediately preceding action verb ('نهانا ', 'دخل ', 'صلى ')!
            cut_unvoc = m_prop.start()
            m_verb = LEADING_PROPHET_ACTION_VERB_RE.search(w_unvoc[:cut_unvoc])
            if m_verb:
                cut_unvoc = m_verb.start(1)
            cut_at = _map_clean_pos_to_orig(working, cut_unvoc)
            cand_matn = working[cut_at:].strip()
            if len(normalize_ar(cand_matn).split()) >= 3:
                return sah, cand_matn, False

    # Step 5: Dedicated Athar/Maqtu' chain-end fallback when isnad STILL leaked!
    if ISNAD_LEAK_RE.search(normalize_ar(matn)[:80]):
        athar_res = _extract_athar_chain_end(working)
        if athar_res is not None:
            return athar_res[0], athar_res[1], False

    return sah, matn, False


def _is_ref_only_stub(block_text: str) -> bool:
    """True for secondary isnad pointers ('بمثله / نحوه / بهذا الإسناد / بهذا المعنى') with NO independent Matn."""
    if '"' in block_text or "«" in block_text:
        return False
    norm_b = normalize_ar(block_text)
    words = norm_b.split()
    if len(words) > 42:
        return False
    if ZIYADAH_IN_STUB_RE.search(norm_b):
        return False
    return bool(REF_ONLY_END_RE.search(norm_b))


def _classify_narration_type(
    *,
    matn_orig: str,
    sahabi_name: str,
    raw_block: str,
    verdict: ArnautVerdict,
    inherited_marfu: bool = False,
) -> NarrationType:
    """Classify Abu Dawud narration into marfu / qudsi / mawquf / maqtu / muallaq."""
    expanded_matn = expand_islamic_ligatures(matn_orig)
    unvoc_matn = strip_diacritics(expanded_matn).translate(ARABIC_CHAR_MAP)
    if QUDSI_UNVOC_RE.search(unvoc_matn):
        return "qudsi"

    if verdict.is_maqtu_hint:
        return "maqtu"
    if verdict.is_mawquf_hint:
        sah_norm = normalize_ar(sahabi_name)
        matn_norm = normalize_ar(matn_orig)
        if sah_norm and KNOWN_TABIIN_SPEAKER_RE.match(sah_norm) and not SAHABI_SUBJECT_IN_MATN_RE.search(matn_norm):
            return "maqtu"
        return "mawquf"

    full_norm = normalize_ar(raw_block)
    if PROPHET_ANCHOR_NORM_RE.search(full_norm):
        first_line_norm = normalize_ar(raw_block.splitlines()[0]) if raw_block else ""
        if not ISNAD_STARTER_NORM_RE.match(first_line_norm) and not re.match(
            r"^(?:قال|قالت|عن|ان|سمعت)\b", first_line_norm
        ):
            return "muallaq"
        return "marfu"

    # If this hadith is a 'بهذا الإسناد / بهذا الحديث، قال:' Ziyadah to a Marfu' hadith in the same chapter -> marfu!
    if inherited_marfu:
        return "marfu"

    # No explicit prophetic anchor anywhere in the hadith!
    sah_norm = normalize_ar(sahabi_name)
    matn_norm = normalize_ar(matn_orig)
    if sah_norm and KNOWN_TABIIN_SPEAKER_RE.match(sah_norm) and not SAHABI_SUBJECT_IN_MATN_RE.search(matn_norm):
        return "maqtu"
    return "mawquf"


@dataclass
class _RawBlock:
    raw_num: int
    sub_num: str | None
    vol: str | None
    page_num: int | None
    start_page_idx: int
    end_page_idx: int
    chapter_ar: str
    line_records: list[tuple[int, str]] = field(default_factory=list)


def _repair_monotonic_typos(blocks: list[_RawBlock]) -> int:
    """Repair documented Turath OCR digit typos using strict monotonic neighbor checks."""
    repaired = 0
    n = len(blocks)

    def next_non_slash_num(start_idx: int) -> int | None:
        for j in range(start_idx, min(n, start_idx + 6)):
            if blocks[j].sub_num is None:
                return blocks[j].raw_num
        return None

    # Pass 1: single isolated OCR typo
    for i in range(n):
        if blocks[i].sub_num is not None:
            continue
        prev_n = blocks[i - 1].raw_num if i > 0 else 0
        nxt_n = next_non_slash_num(i + 1)
        if prev_n > 0 and nxt_n is not None and nxt_n == prev_n + 2 and blocks[i].raw_num != prev_n + 1:
            blocks[i].raw_num = prev_n + 1
            repaired += 1

    # Pass 2: double consecutive OCR typos (e.g. p3124: 3758, 3759 -> 3708, 3709)
    for i in range(n - 1):
        if blocks[i].sub_num is not None or blocks[i + 1].sub_num is not None:
            continue
        prev_n = blocks[i - 1].raw_num if i > 0 else 0
        nxt2_n = next_non_slash_num(i + 2)
        if (
            prev_n > 0
            and nxt2_n is not None
            and nxt2_n == prev_n + 3
            and blocks[i].raw_num != prev_n + 1
            and blocks[i + 1].raw_num != prev_n + 2
        ):
            blocks[i].raw_num = prev_n + 1
            blocks[i + 1].raw_num = prev_n + 2
            repaired += 2

    return repaired


@register_parser
class AbuDawudParser(BaseBookParser):
    """Isolated parser for Sunan Abi Dawud (117359 — Dar al-Risalah / Shu'ayb al-Arna'ut)."""

    book_id = 117359

    def parse(self) -> list[RawExtractedItem]:
        # Pass 1: Split all author content pages into clean body + footnote and stitch footnotes!
        page_records: list[tuple[int, str | None, int | None, str, str]] = []
        fn_stream: list[tuple[int, str]] = []

        for idx1, vol, page_num, raw_text, default_chapter in self.iter_author_pages(
            skip_non_author=True
        ):
            body, fn_raw = split_risalah_page(raw_text)
            if is_risalah_cover_page(vol, page_num, body, book_short_title_norm="سنن ابي داود"):
                continue
            page_records.append((idx1, vol, page_num, body, default_chapter))
            fn_stream.append((idx1, fn_raw))

        fn_map = stitch_risalah_footnotes(fn_stream, marker_style="caret")

        # Pass 2: Segment body stream into numbered hadith blocks while tracking exact inline chapter!
        blocks: list[_RawBlock] = []
        current: _RawBlock | None = None
        heading_stack: list[tuple[int, str]] = []
        title_fn_keys: set[tuple[int, int]] = set()

        def current_chapter_str(fallback: str) -> str:
            return " > ".join(t for _, t in heading_stack) if heading_stack else fallback

        for idx1, vol, page_num, body, default_chapter in page_records:
            if not body:
                continue
            # Repair 253 broken Turath markers: `(¬<span data-type="title"...>١).` -> `(^١).\n<span ...>`
            b = BROKEN_CARET_SPAN_RE.sub(r"(^\2)\3\n\1", body)
            # Repair swallowed numbers inside </span> & split-line #5220 & stray diacritics on digits
            b = SWALLOWED_NUM_SPAN_RE.sub(r"</span>\n\1 \2", b)
            b = SPLIT_LINE_NUM_DASH_RE.sub(r"</span>\n\1 \2 ", b)
            b = LEADING_DIGIT_DIAC_RE.sub(r"\1\2", b)
            b = INNER_DIGIT_DIAC_RE.sub(r"\1\2", b)

            # Turn inline <span data-type="title"> (plus any trailing chapter-heading footnote marker!)
            # into sentinel lines so chapter-heading notes like 'هذا التبويب أثبتناه' don't attach to hadiths!
            def _span_to_sentinel(m: re.Match[str]) -> str:
                attrs, inner, trail_fn = m.group(1), m.group(2), m.group(3)
                if trail_fn:
                    for k in extract_page_markers_from_text(trail_fn, idx1, fn_map, marker_style="caret"):
                        title_fn_keys.add(k)
                lm = DATA_LEVEL_RE.search(attrs)
                lvl = int(lm.group(1)) if lm else 2
                title_clean = clean_raw_markup(inner, preserve_newlines=False)
                # Strip any leftover '(^١)' inside chapter title itself
                title_clean = strip_body_footnote_markers(title_clean).strip()
                if not title_clean:
                    return "\n"
                return f"\n@@TITLE:{lvl}:{title_clean}@@\n"

            b = TITLE_SPAN_FULL_RE.sub(_span_to_sentinel, b)
            # Split inline hadith starts onto their own line
            b = INLINE_HADITH_SPLIT_RE.sub(r"\1\n\2", b)

            for raw_line in b.splitlines():
                ls = raw_line.strip()
                if not ls:
                    continue

                m_tit = re.match(r"^@@TITLE:(\d+):(.*)@@$", ls)
                if m_tit:
                    lvl = int(m_tit.group(1))
                    tit = m_tit.group(2).strip()
                    while heading_stack and heading_stack[-1][0] >= lvl:
                        heading_stack.pop()
                    heading_stack.append((lvl, tit))
                    continue

                new_num: int | None = None
                new_sub: str | None = None
                rest_text: str = ""

                m_sl = SLASH_NUM_LINE_RE.match(ls)
                if m_sl:
                    new_num = int(m_sl.group(1).translate(ARABIC_CHAR_MAP))
                    new_sub = f"/{m_sl.group(2).translate(ARABIC_CHAR_MAP)}"
                    rest_text = m_sl.group(3).strip()
                else:
                    m_marg = MARGINAL_M_LINE_RE.match(ls)
                    if m_marg:
                        new_num = int(m_marg.group(1).translate(ARABIC_CHAR_MAP))
                        new_sub = " (م)"
                        rest_text = m_marg.group(3).strip()
                    else:
                        m_alif = ALIF_OCR_NUM_LINE_RE.match(ls)
                        if m_alif:
                            digits_ascii = m_alif.group(1).translate(ARABIC_CHAR_MAP)
                            new_num = int("1" + digits_ascii)
                            rest_text = m_alif.group(2).strip()
                        else:
                            m_dash = DASH_NUM_LINE_RE.match(ls)
                            if m_dash:
                                cand_rest = m_dash.group(2).strip()
                                cand_norm = normalize_ar(cand_rest)
                                if not CHAPTER_TITLE_NORM_RE.match(cand_norm):
                                    new_num = int(m_dash.group(1).translate(ARABIC_CHAR_MAP))
                                    rest_text = cand_rest
                            else:
                                m_nd = NODASH_NUM_LINE_RE.match(ls)
                                if m_nd:
                                    cand_rest = m_nd.group(2).strip()
                                    cand_norm = normalize_ar(cand_rest)
                                    if ISNAD_STARTER_NORM_RE.match(cand_norm):
                                        new_num = int(m_nd.group(1).translate(ARABIC_CHAR_MAP))
                                        rest_text = cand_rest

                if new_num is not None:
                    current = _RawBlock(
                        raw_num=new_num,
                        sub_num=new_sub,
                        vol=vol,
                        page_num=page_num,
                        start_page_idx=idx1,
                        end_page_idx=idx1,
                        chapter_ar=current_chapter_str(default_chapter),
                    )
                    blocks.append(current)
                    if rest_text:
                        current.line_records.append((idx1, rest_text))
                elif current is not None:
                    current.end_page_idx = idx1
                    current.line_records.append((idx1, ls))

        # Pass 3: Monotonic typo repair on printed/OCR hadith numbers
        _repair_monotonic_typos(blocks)

        # Pass 4: Pre-separate body vs remark lines for every block & collect claimed footnote keys
        split_blocks: list[
            tuple[
                _RawBlock,
                list[tuple[int, str]],
                list[tuple[int, str]],
                list[tuple[int, int]],
                list[tuple[int, int]],
                bool,
            ]
        ] = []
        claimed_fn_keys: set[tuple[int, int]] = set(title_fn_keys)

        for blk in blocks:
            body_lns, remark_lns = _separate_abudawud_remarks_lines(blk.line_records)
            body_refs: list[tuple[int, int]] = []
            remark_refs: list[tuple[int, int]] = []
            used_typo_paren = False

            for p_idx, ln in body_lns:
                refs = extract_page_markers_from_text(ln, p_idx, fn_map, marker_style="caret")
                if refs and "(^" not in ln:
                    used_typo_paren = True
                for r in refs:
                    if r not in body_refs:
                        body_refs.append(r)
                        claimed_fn_keys.add(r)

            for p_idx, ln in remark_lns:
                refs = extract_page_markers_from_text(ln, p_idx, fn_map, marker_style="caret")
                for r in refs:
                    if r not in remark_refs:
                        remark_refs.append(r)
                        claimed_fn_keys.add(r)

            split_blocks.append((blk, body_lns, remark_lns, body_refs, remark_refs, used_typo_paren))

        # Recover orphan unclaimed page footnotes (e.g. p3041 where body dropped '(^1)')
        for blk, body_lns, remark_lns, body_refs, remark_refs, _ in split_blocks:
            if not body_refs:
                body_end_p = body_lns[-1][0] if body_lns else blk.end_page_idx
                for p_cand in (body_end_p, blk.start_page_idx):
                    key1 = (p_cand, 1)
                    if key1 in fn_map and key1 not in claimed_fn_keys:
                        body_refs.append(key1)
                        claimed_fn_keys.add(key1)
                        break

        # Pass 5: Build clean RawExtractedItems with grading, remark separation, and ref-only folding
        items: list[RawExtractedItem] = []
        last_accepted_item: RawExtractedItem | None = None
        last_item_any: RawExtractedItem | None = None
        last_verdict: ArnautVerdict | None = None

        for blk, body_lns, remark_lns, body_refs, remark_refs, used_typo_paren in split_blocks:
            hadith_num_str = f"{blk.raw_num}{blk.sub_num}" if blk.sub_num else str(blk.raw_num)
            raw_body = "\n".join(ln for _, ln in body_lns).strip()
            raw_remark = "\n".join(ln for _, ln in remark_lns).strip()

            hadith_body = strip_body_footnote_markers(
                raw_body, strip_typo_parens=used_typo_paren
            ).strip()
            compiler_remark = strip_body_footnote_markers(raw_remark).strip()

            # Grade strictly from the hadith's OWN body footnotes first!
            # Only fall back to remark footnotes if body has NO grading footnote at all.
            body_fn_texts = [fn_map[k] for k in body_refs if k in fn_map]
            verdict = classify_arnaut_verdict(
                body_fn_texts,
                compiler_name="أبو داود",
                compiler_remark=compiler_remark,
                prev_verdict=last_verdict,
            )
            if verdict.grade_tier == "unknown" and remark_refs:
                rem_fn_texts = [fn_map[k] for k in remark_refs if k in fn_map]
                rem_verdict = classify_arnaut_verdict(
                    rem_fn_texts,
                    compiler_name="أبو داود",
                    compiler_remark=compiler_remark,
                    prev_verdict=last_verdict,
                )
                if rem_verdict.grade_tier != "unknown":
                    verdict = rem_verdict

            # Fold pure secondary-chain pointers ('بمثله / نحوه / بهذا الإسناد') into preceding accepted hadith!
            if (
                _is_ref_only_stub(hadith_body)
                and last_accepted_item is not None
                and verdict.grade_tier != "daif_consensus"
            ):
                last_accepted_item.internal_takhrij.append(
                    {
                        "hadith_num": hadith_num_str,
                        "vol": blk.vol,
                        "page_num": blk.page_num,
                        "chapter_ar": blk.chapter_ar,
                        "reason": "ref_only_stub",
                    }
                )
                if verdict.grade_tier != "unknown":
                    last_verdict = verdict
                continue

            same_ch_prev = bool(last_item_any and last_item_any.chapter_ar == blk.chapter_ar)
            prev_sah = last_item_any.sahabi_name if last_item_any else ""
            prev_was_marfu = bool(
                last_item_any and last_item_any.narration_type in {"marfu", "qudsi"}
            )

            sahabi_name, matn_original, inherited_chain = _extract_abudawud_sahabi_and_matn(
                hadith_body,
                prev_sahabi=prev_sah,
                same_chapter_as_prev=same_ch_prev,
            )
            matn_original = strip_body_footnote_markers(
                matn_original, strip_typo_parens=used_typo_paren
            ).strip()

            narration_type = _classify_narration_type(
                matn_orig=matn_original,
                sahabi_name=sahabi_name,
                raw_block=hadith_body,
                verdict=verdict,
                inherited_marfu=(inherited_chain and same_ch_prev and prev_was_marfu),
            )

            item = self.make_item(
                hadith_num=hadith_num_str,
                vol=blk.vol,
                page_num=blk.page_num,
                chapter_ar=blk.chapter_ar,
                sahabi_name=sahabi_name,
                matn_original=matn_original,
                grade_tier=verdict.grade_tier,
                grade_authenticated_by=verdict.grade_authenticated_by,
                grade_weakened_list=verdict.grade_weakened_list,
                grade_note_ar=verdict.grade_note_ar,
                narration_type=narration_type,
                drop_reason=verdict.drop_reason,
                raw_footnote=verdict.verdict_footnote_raw,
            )
            items.append(item)
            last_item_any = item

            if verdict.grade_tier != "unknown":
                last_verdict = verdict
            if item.grade_tier != "daif_consensus":
                last_accepted_item = item

        return items


if __name__ == "__main__":
    from scripts.pipeline.book_gate_runner import run_book_gate

    passed, _ = run_book_gate(117359)
    raise SystemExit(0 if passed else 2)
