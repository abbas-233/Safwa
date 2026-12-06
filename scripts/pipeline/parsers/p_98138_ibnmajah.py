"""Isolated Stage A parser for Sunan Ibn Majah (turath_id=98138, rank 06).

Edition: Dar al-Risalah al-Alamiyyah (edited by Shu'ayb al-Arna'ut, Adil Murshid,
Muhammad Kamil Qarah Balali, and Abd al-Latif Hirz Allah, 2009).
Relies on p_risalah_base.py for Wave-2 footnote splitting, multi-page stitching
(marker_style='paren' with Quranic ﴿...﴾ protection), and Shu'ayb al-Arna'ut grading.

Key empirical adaptations documented in 06_98138_ibnmajah_structure_report.md:
  - Explicitly skips 59 intro pages (vol=='مقدمة', omitted from meta.indexes.non_author)
    + 13 per-volume cover/copyright pages (pg 1, 3, 4 across vols 1..5).
  - Strips 54 printed dot-filler pages ('. . . . .') and 4 end-of-volume colophons
    ('تم الجزء ... من "سنن ابن ماجه" / ويليه الجزء ...', including inline on p2635).
  - Resolves all 63 <span data-type="title"> tags missing data-level via meta.indexes.headings
    and Arabic heading heuristics ('أبواب/كتاب' -> L1, 'N - باب' -> L2, sub-virtue -> L3).
  - Splits 2,526+ inline hadith starts ('(١). ٢ - حَدَّثَنَا ...'), captures all 5 asterisked
    Abu al-Hasan al-Qattan Zawa'id ('* ٧٤ -', '* ٧٥ -', '* ٤٥١ -', '*٥٩٦ -', '* ٩٨٨ -'),
    all 73 marginal '(م)' narrations (both 'N م -' and '#285 - (م)'), slash sub-numbers
    ('#342/1', '#342/2'), stray punctuation ('-١٨٤٠ -', '،٤١٤٢ -'), unnumbered #1293 (p904),
    and repairs OCR typos monotonically (p668: 942->945, p1014: 1485->1458).
  - Protects Quranic verse numbers inside ﴿...﴾ (notably p2100: '﴿وَالطُّورِ (١) وَكِتَابٍ مَسْطُورٍ (٢)﴾')
    when matching and stripping parenthesized footnote markers (100.00% bijective match: 5,065/5,065).
  - Separates Imam Ibn Majah's trailing remarks ('قال ابن ماجه:' / 'قال أبو عبد الله بن ماجه:')
    and Abu al-Hasan al-Qattan's trailing mutaba'at/glosses ('قال أبو الحسن القطان/بن سلمة: ...')
    from matn_original BEFORE footnote attribution, while preserving Qattan's own numbered Zawa'id.
  - Exploits Dar al-Risalah's 'Newline-Before-Sahabi' formatting (73.0%) + Tahwil ('ح')
    + 'بهذا الإسناد / بإسناده' Ziyadah inheritance + Athar/Maqtu' chain-end stripper.
  - Folds pure secondary-chain pointers ('بمثله / نحوه / بهذا الإسناد') into the immediately
    preceding accepted hadith's internal_takhrij without losing any Ziyadah.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re

from scripts.pipeline.base_parser import BaseBookParser
from scripts.pipeline.book_gate_runner import register_parser
from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    ISNAD_LEAK_RE,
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

# Inline HTML title spans (with optional trailing paren footnote marker like 'أبواب السنة</span> (١)')
TITLE_SPAN_FULL_RE = re.compile(
    r'<span\s+data-type="title"([^>]*)>(.*?)</span>(\s*\([٠-٩0-9]{1,2}\)\s*\.?)?',
    re.DOTALL | re.IGNORECASE,
)
DATA_LEVEL_RE = re.compile(r'data-level="(\d+)"', re.IGNORECASE)
LEADING_DIGIT_DIAC_RE = re.compile(r"(?m)^([ \t]*)[\u064B-\u065F\u0670]+([٠-٩0-9]+)")
INNER_DIGIT_DIAC_RE = re.compile(r"(?m)^([ \t]*[٠-٩0-9]+)[\u064B-\u065F\u0670]+([٠-٩0-9]+\s*[-–—])")

# End-of-volume colophons (p571, p1228, p1917, p2635)
COLOPHON_STAR_LINE_RE = re.compile(r"(?m)^\s*\*\s*\*\s*\*\s*$")
COLOPHON_TAIL_RE = re.compile(
    r"(?ms)^\s*تم\s+الجزء\s+(?:الأول|الثاني|الثالث|الرابع|الخامس)\s+من\s+\"?سنن\s+ابن\s+ماج[ةه]\"?.*$"
)

# Inline hadith starts on same line after sentence end / footnote marker:
# e.g. '... (١). ٢ - حدَّثنا ...' or '... (١). *٥٩٦ - قَالَ أَبُو الْحَسَنِ:' or '... (١). ٢٨٥ - (م) حَدَّثَنَا'
INLINE_HADITH_SPLIT_RE = re.compile(
    r"([\.\)\"»؟!])\s+((?:\*\s*)?[٠-٩0-9]{1,5}(?:\s*(?:/\s*[٠-٩0-9]{1,2}|[\(\s]*م[\)\s]*))?\s*[-–—]\s*"
    r"(?:\(\s*م\s*\)\s*)?"
    r"(?:\[?\s*ق[\u064B-\u065F]*ال|ح[\u064B-\u065F]*د[\u064B-\u065F]*ث|"
    r"أ[\u064B-\u065F]*خ[\u064B-\u065F]*ب|أ[\u064B-\u065F]*ن[\u064B-\u065F]*ب|"
    r"ع[\u064B-\u065F]*ن\s|س[\u064B-\u065F]*م[\u064B-\u065F]*ع[\u064B-\u065F]*ت\s|"
    r"و[\u064B-\u065F]*ح[\u064B-\u065F]*د[\u064B-\u065F]*ث))"
)

# Line-level hadith header matchers
STAR_NUM_LINE_RE = re.compile(r"^\s*\*\s*([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$")
STRAY_PUNCT_NUM_LINE_RE = re.compile(r"^\s*[-–—،,]\s*([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$")
SLASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*/\s*([٠-٩0-9]{1,2})\s*[-–—]\s*(.*)$")
MARGINAL_M_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*[\(\s]*(م)[\)\s]*[-–—]\s*(.*)$")
DASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$")
NODASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s+(.*)$")
AFTER_DASH_MARGINAL_RE = re.compile(r"^\(\s*م\s*\)\s*(.*)$")

ISNAD_STARTER_NORM_RE = re.compile(
    r"^(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|انباني|وحدثنا|واخبرنا|سمعت|عن |قال )"
)
CHAPTER_TITLE_NORM_RE = re.compile(r"^(?:باب\b|كتاب\b|ابواب\b|تفريع\b|اول كتاب\b)")

# Trailing Imam Ibn Majah & transmitter Abu al-Hasan al-Qattan remarks/mutaba'at
# NEVER matches Caliph 'قال أبو بكر:' or narrator 'قال أبو هريرة:'!
IBNMAJAH_REMARK_LINE_UNVOC_RE = re.compile(
    r"(?m)^(?:[\*•]\s*)?\[?(?:و\s*)?قال\s+"
    r"(?:ابن\s+ماج[ةه](?:\s+[^\n:]{0,25})?|"
    r"ابو\s+عبد\s+الله(?:\s+(?:ابن|بن)\s+ماج[ةه]|\s+محمد\s+بن\s+يزيد(?:\s+بن\s+ماج[ةه])?)?|"
    r"ابو\s+الحسن(?:\s+بن\s+سلمه)?(?:\s+القطان)?(?:\s*\([٠-٩0-9]{1,2}\))?)\s*\]?\s*(?:\([٠-٩0-9]{1,2}\)\s*)?:"
)
IBNMAJAH_REMARK_INLINE_UNVOC_RE = re.compile(
    r"(?:[\.\!\؟\"»\)]\s+)"
    r"((?:[\*•]\s*)?\[?(?:و\s*)?قال\s+"
    r"(?:ابن\s+ماج[ةه](?:\s+[^\n:]{0,25})?|"
    r"ابو\s+عبد\s+الله(?:\s+(?:ابن|بن)\s+ماج[ةه]|\s+محمد\s+بن\s+يزيد(?:\s+بن\s+ماج[ةه])?)?|"
    r"ابو\s+الحسن(?:\s+بن\s+سلمه)?(?:\s+القطان)?(?:\s*\([٠-٩0-9]{1,2}\))?)\s*\]?\s*(?:\([٠-٩0-9]{1,2}\)\s*)?:)"
)

# Leading transmitter prefix on numbered Qattan Zawa'id (*74, *75, *451, *596, *988)
LEADING_QATTAN_ISNAD_PREFIX_RE = re.compile(
    r"^(?:\*\s*)?\[?\s*(?:و\s*)?قال\s+ابو\s+الحسن(?:\s+(?:القطان|بن\s+سلمه))?\s*\]?"
    r"\s*(?:\([٠-٩0-9]{1,2}\)\s*)?:\s*"
)

# Chain-pointer with Ziyadah (inherits Sahabi & marfu from preceding hadith in same chapter)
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
    r"بهذا|بمعناه\s+سواء|نحوه\s+سواء|مثله\s+سواء|فذكر\s+الحديث|وساق\s+الحديث|"
    r"عن\s+النبي\s+صلي\s+الله\s+عليه\s+وسلم|عن\s+رسول\s+الله\s+صلي\s+الله\s+عليه\s+وسلم)"
    r"(?:\s+(?:مختصرا|سواء|مرسلا|موقوفا|ولم\s+يرفعه|اتم\s+منه))?)\s*$"
)
ZIYADAH_IN_STUB_RE = re.compile(
    r"(?:غير\s+انه|الا\s+انه|الا\s+ان|وزاد|زاد\s+فيه|وزادت|وقال\s+فيه|وفيه\s*:|قال\s*:|فقال\s*:|"
    r"ولفظه|قالت\s*:|ليس\s+فيه\s+ذكر)"
)

# Qudsi & Prophetic anchors (applied AFTER expand_islamic_ligatures so ﷿/﵎/﷾ match)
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

# Dar al-Risalah Newline-Before-Sahabi line opener
SAHABI_LINE_START_UNVOC_RE = re.compile(
    r"^(?:و\s*)?(?:انه\s+سمع|انها\s+سمعت|انه\s+راي|انها\s+رات|اظنه\s+عن|عن|ان|سمعت|حدثتن[اي]|حدثن[اي]|اخبرتن[اي]|اخبرن[اي]|"
    r"حدث|قال|قالت|شهدت|اتيت|رايت|سالت|خطبنا|خطب)\s+"
    r"([^\n،:؛\"\(\-]{2,55}?)"
    r"(?=(?:\s*[\uFD41-\uFD45\uFD4D]|\s+رضي\s+الله\s+عن(?:ه|ها|هما|هم|هن))?"
    r"(?:\s*[-–—\(][^\n]{1,40}[-–—\)])?"
    r"\s*(?:،\s*)?(?::|\bقال\b|\bقالت\b|\bقالا\b|\bيقول\b|\bتقول\b|\bان\s|\bانه\s|\bانها\s|\bانهم\s|\bانهما\s|\bعن\s+(?:النبي|رسول\s+الله)|"
    r"\bيحدث|\bتحدث|\bسمع\s|\bسمعت\s|\bراي\s|\bرايت\s|\bكان\s|\bكانت\s|\bصلي\s|\bصلت\s|\bنهي\s|\bامر\s|\bسئل\s|\bسئلت\s|"
    r"\bسال\s|\bسالت\s|\bدخل\s|\bدخلت\s|\bخرج\s|\bخرجت\s|\bاتي\s|\bاتت\s|\bاتيت\s|\bجاء\s|\bجاءت\s|\bقدم\s|\bقدمت\s|"
    r"\bتوضا\s|\bجلبت\s|\bكنت\s|\bكنا\s|\bاخبر\s|\bاخبرت\s|\bاخبرته|\bحدثه|\bحدثها|\bحدثته|\bارسل\s|\bارسلت\s|\bبعث\s|\bبعثت\s|"
    r"\bبمعني|\bبهذا|\bبمثله|\bنحوه|\bبنحوه|\bمثله|\bيرفعه|\bرفعه|\bيبكي|\bفي\s+حديث|\bفي\s+قوله|\bقيل\s+له))"
)

ISNAD_ONLY_LINE_NORM_RE = re.compile(
    r"^(?:حدثنا|حدثني|حدثثا|حاثنا|حد\s+ثنا|حدثت\b|حدثناه|اخبرنا|اخبرني|انبانا|انباني|"
    r"وحدثنا|واخبرنا|قرات\s+علي|قري\s+علي|وقرات\s+في\s+كتاب|قرات\s+في\s+كتاب|كتب\s+الي|"
    r"و?باسناده|و?بهذا\s+الاسناد|و?قال\s+\S+(?:\s+\S+){0,3}\s+و?(?:حدثن[اي]|اخبرن[اي])|"
    r"عن\s|سمعت\s+\S+\s+يحدث|وسمعت\s+\S+\s+يحدث)"
)
PURE_ISNAD_TAIL_LINE_NORM_RE = re.compile(r"^(?:عن\s+[^\.\":]{2,65})$")

NON_SAHABI_WORDS_RE = re.compile(
    r"^(?:النبي|رسول الله|نبي الله|الله|ربه|صلاه|صيام|زكاه|حج|وضوء|غسل|نكاح|طلاق|بيع|"
    r"التمر|الزبيب|قوله|حديث|حديث ابي|باب|شيء|رجلين|الناس|اهل الجاهليه|ما |ان |لا |"
    r"الجمعه|العيد|الوتر|القنوت|الاذان|الاقامه|الطهاره|الماء|الدعاء|الصلاه|الزكاه|الصوم)$"
)
NON_SAHABI_VERB_IN_NAME_RE = re.compile(
    r"\b(?:اختصما|يستشئمون|يكرهان|يروي|يقولون|كانا|كانوا|انهما|انهم|سالت|فسالنا|فاعجبني|فقلت)\b"
)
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
    s = re.sub(
        r"\s+(?:في\s+هذا\s+(?:الخبر|الحديث)|عن\s+هذا\s+القول|"
        r"ح[\u064B-\u065F]*د[\u064B-\u065F]*ث[\u064B-\u065F]*ت[\u064B-\u065F]*ه|"
        r"ح[\u064B-\u065F]*ي[\u064B-\u065F]*ن\s+.*|ف[\u064B-\u065F]*ي\s+أ[\u064B-\u065F]*ن[\u064B-\u065F]*ا[\u064B-\u065F]*س.*)$",
        "",
        s,
    ).strip(" ،,:؛.-ـ")
    if "." in s or "؟" in s:
        return ""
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
    if re.match(r"^(?:صلاه|صيام|التمر|حديث|حديثا|رجلين|الناس|ان اهل|انه|انها|انما|من |لا |قد |كان |لما |اذا |ليس )\b", sn):
        return ""
    return s[:80]


def _separate_ibnmajah_remarks_lines(
    line_records: list[tuple[int, str]],
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Split a hadith's (page_idx, line) list into (body_lines, remark_lines).

    Strictly preserves numbered Qattan Zawa'id openers ('* 74 - [قال أبو الحسن]: حدثنا...')
    when at line 0, while separating trailing Imam Ibn Majah remarks ('قال ابن ماجه:',
    'قال أبو عبد الله بن ماجه:') and trailing Abu al-Hasan al-Qattan mutaba'at/glosses!
    """
    if not line_records:
        return [], []

    for idx, (p_idx, ln) in enumerate(line_records):
        unvoc = strip_diacritics(ln).translate(ARABIC_CHAR_MAP).strip()

        if IBNMAJAH_REMARK_LINE_UNVOC_RE.match(unvoc):
            if idx == 0:
                continue
            prev_unvoc = strip_diacritics(line_records[idx - 1][1]).translate(ARABIC_CHAR_MAP).strip()
            if re.search(r"(?:\(\s*ح\s*\)|[\s،\.]ح)\s*$", prev_unvoc):
                continue
            before_text = "\n".join(x[1] for x in line_records[:idx])
            if len(normalize_ar(before_text).split()) >= 3:
                return line_records[:idx], line_records[idx:]

        m_inl = IBNMAJAH_REMARK_INLINE_UNVOC_RE.search(unvoc)
        if m_inl:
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
        end_at = _map_clean_pos_to_orig(working, m_qq.end(1), include_diac=True)
        cand = working[end_at:].lstrip(" ،,:؛.-ـ\n")
        cand = re.sub(r"^[-–—]\s*يعني[^-–—]{1,35}[-–—]\s*:?\s*", "", cand).lstrip(" ،,:؛.-ـ\n")
        if sah and len(normalize_ar(cand).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(cand)[:80]):
            return sah, cand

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


def _extract_ibnmajah_sahabi_and_matn(
    block_text: str,
    *,
    prev_sahabi: str = "",
    same_chapter_as_prev: bool = False,
) -> tuple[str, str, bool]:
    """Hybrid Dar al-Risalah isnad stripper tuned for Sunan Ibn Majah (98138)."""
    text = block_text.strip()
    if not text:
        return "", "", False

    # Step 0: Strip leading Abu al-Hasan al-Qattan opener on numbered Zawa'id (*74, *75, *451, *596, *988)
    unvoc0 = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    m_lead = LEADING_QATTAN_ISNAD_PREFIX_RE.match(unvoc0)
    if m_lead:
        cut0 = _map_clean_pos_to_orig(text, m_lead.end())
        rest0 = text[cut0:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(rest0).split()) >= 4:
            text = rest0

    # Step 1: Handle Tahwil ('ح') — slice after the LAST 'ح' before Prophet/Matn anchor
    unvoc_full = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    p_anchor = re.search(
        r"(?:ان|عن)\s+(?:رسول الله|النبي)\b|(?:قال|سمعت|رايت|كان|نهي|امر)\s+(?:رسول الله|النبي)\b|[\uFDFA\uFD4C]",
        unvoc_full,
    )
    tahwil_lim = p_anchor.start() if p_anchor else min(len(unvoc_full), 650)
    tahwils = list(
        re.finditer(
            r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)(?:[\s،.:؛\-\n]+(?:و?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|ثنا|نا|قال\s+حدثن[اي]|قال\s+اخبرن[اي]|قال\s+وحدثن[اي])))\b",
            unvoc_full[:tahwil_lim],
        )
    )
    working = text
    if tahwils:
        cut_t = _map_clean_pos_to_orig(text, tahwils[-1].start(), include_diac=True)
        cand_after_h = text[cut_t:].lstrip(" \u064B\u064C\u064D\u064E\u064F\u0650\u0651\u0652\u0670،,:؛.-ـ\n")
        cand_after_h = re.sub(r"^(?:\(\s*ح\s*\)|ح)[\s،.:؛\-\n]*", "", cand_after_h)
        if len(normalize_ar(cand_after_h).split()) >= 4:
            working = cand_after_h

    # Step 1.5: Handle 'بهذا الإسناد / بإسناده ومعناه / بهذا الحديث' WITH Ziyadah
    w_unvoc_15 = strip_diacritics(working).translate(ARABIC_CHAR_MAP)
    m_cpz = CHAIN_POINTER_ZIYADAH_UNVOC_RE.match(w_unvoc_15)
    if m_cpz:
        cut_z = _map_clean_pos_to_orig(working, m_cpz.start(1))
        cand_z = working[cut_z:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(cand_z).split()) >= 2 and not ISNAD_LEAK_RE.search(normalize_ar(cand_z)[:80]):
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
                if cand_s and not KNOWN_TABIIN_SPEAKER_RE.match(normalize_ar(cand_s)):
                    inh_sah = cand_s
            if not inh_sah and same_chapter_as_prev and prev_sahabi:
                inh_sah = prev_sahabi
            return inh_sah, cand_z, True

    # Step 2: Dar al-Risalah Newline-Before-Sahabi golden path (73.0% of Ibn Majah!)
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
                    tail_lines = [rest_of_line] if rest_of_line else []
                    tail_lines.extend(lines[idx + 1 :])
                    candidate = "\n".join(tail_lines).strip()
                    cand_norm = normalize_ar(candidate)
                    if sahabi and len(cand_norm.split()) >= 3 and not ISNAD_LEAK_RE.search(cand_norm[:80]):
                        return sahabi, candidate, False
                break

    # Step 3: Standard extractor on working text
    sah, matn = extract_sahabi_and_matn(working)
    sah = _clean_sahabi(sah)
    matn_norm = normalize_ar(matn)

    clipped_before_prophet = bool(
        not sah and re.match(r"^(?:رسول\s+الله|النبي)\b", matn_norm) and len(matn) < len(working) - 10
    )

    if (not sah or clipped_before_prophet or ISNAD_LEAK_RE.search(matn_norm[:80])) and ISNAD_ONLY_LINE_NORM_RE.match(
        normalize_ar(working[:90])
    ):
        w_unvoc = strip_diacritics(working).translate(ARABIC_CHAR_MAP)
        m_prop = re.search(
            r"(?:ان|عن)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
            r"(?:قال|سمعت|رايت|كان|نهي|نهانا|امر|امرنا|صلي|دخل|خرج|خطب|سئل|قضي|بعث)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
            r"(?:رسول\s+الله|النبي)\s*[-–—\(\s]*[\uFDFA\uFD4C]",
            w_unvoc,
        )
        m_quote = re.search(r"[\"«]", w_unvoc)
        search_end = (
            m_prop.start()
            if m_prop
            else (m_quote.start() if m_quote and m_quote.start() < 450 else min(len(w_unvoc), 420))
        )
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
                r"(?=\s*(?:،|:|\bقال\b|\bقالت\b|\bقالا\b|\bيقول\b|\bتقول\b|\bان\b|\bانه\b|\bانها\b|"
                r"\bعن\b|\bسمع\b|\bسمعت\b|\bراي\b|\bرايت\b|\bسئل\b|\bسئلت\b|\bكان\b|\bكانت\b|\bرفعه\b|\bيرفعه\b|$))",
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
            cut_unvoc = m_prop.start()
            m_verb = LEADING_PROPHET_ACTION_VERB_RE.search(w_unvoc[:cut_unvoc])
            if m_verb:
                cut_unvoc = m_verb.start(1)
            cut_at = _map_clean_pos_to_orig(working, cut_unvoc)
            cand_matn = working[cut_at:].strip()
            if len(normalize_ar(cand_matn).split()) >= 3:
                return sah, cand_matn, False

    # Step 5: Dedicated Athar/Maqtu' chain-end fallback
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
    max_words = 70 if re.search(r"\bح\b", norm_b) else 42
    if len(words) > max_words:
        return False
    if ZIYADAH_IN_STUB_RE.search(norm_b):
        return False
    if REF_ONLY_END_RE.search(norm_b):
        return True
    # Handle 2-line stub where line 1 ends with 'نحوه/مثله' and line 2 is a short narrator gloss
    # (e.g. '#2842 (م): ... نحوه.\nقال أبو بكر بن أبي شيبة: يخطئ الثوري فيه.')
    lines = [ln.strip() for ln in block_text.splitlines() if ln.strip()]
    if len(lines) == 2 and len(normalize_ar(lines[1]).split()) <= 10:
        if REF_ONLY_END_RE.search(normalize_ar(lines[0])):
            return True
    return False


def _classify_narration_type(
    *,
    matn_orig: str,
    sahabi_name: str,
    raw_block: str,
    verdict: ArnautVerdict,
    inherited_marfu: bool = False,
) -> NarrationType:
    """Classify Ibn Majah narration into marfu / qudsi / mawquf / maqtu / muallaq."""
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

    if inherited_marfu:
        return "marfu"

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
    """Repair printed/OCR digit typos (e.g. p668: 942->945, p1014: 1485->1458) monotonically."""
    repaired = 0
    n = len(blocks)

    def next_non_sub_num(start_idx: int) -> int | None:
        for j in range(start_idx, min(n, start_idx + 6)):
            if blocks[j].sub_num is None:
                return blocks[j].raw_num
        return None

    for i in range(n):
        if blocks[i].sub_num is not None:
            continue
        prev_n = blocks[i - 1].raw_num if i > 0 else 0
        nxt_n = next_non_sub_num(i + 1)
        if prev_n > 0 and nxt_n is not None and nxt_n == prev_n + 2 and blocks[i].raw_num != prev_n + 1:
            blocks[i].raw_num = prev_n + 1
            repaired += 1

    return repaired


def _infer_title_level(
    page_idx: int,
    title_clean: str,
    meta_page_levels: dict[tuple[int, str], int],
) -> int:
    """Resolve level for the 63 <span data-type='title'> tags lacking data-level."""
    t_norm = normalize_ar(title_clean)
    if (page_idx, t_norm) in meta_page_levels:
        return meta_page_levels[(page_idx, t_norm)]
    if re.match(r"^(?:ابواب|كتاب)\b", t_norm):
        return 1
    if re.match(r"^[0-9٠-٩]+\s*[-–—]?\s*باب\b|^باب\b", t_norm):
        return 2
    return 3


@register_parser
class IbnMajahParser(BaseBookParser):
    """Isolated parser for Sunan Ibn Majah (98138 — Dar al-Risalah / Shu'ayb al-Arna'ut)."""

    book_id = 98138

    @property
    def expected_hadith_count(self) -> int | None:
        # meta.indexes.number_max is null in 98138.meta.json; Dar al-Risalah's printed edition
        # spans 1..4341 with #3533 omitted -> 4,340 base hadiths.
        return super().expected_hadith_count or 4340

    def parse(self) -> list[RawExtractedItem]:
        # Build (page_idx, normalized_title) -> level lookup from meta.indexes.headings
        meta_page_levels: dict[tuple[int, str], int] = {}
        for h in self.indexes.get("headings", []):
            p_h = h.get("page")
            if p_h is None:
                continue
            t_h = normalize_ar(clean_raw_markup(str(h.get("title") or ""), preserve_newlines=False))
            if t_h:
                meta_page_levels[(int(p_h), t_h)] = int(h.get("level") or 2)

        # Pass 1: Split all author content pages (explicitly excluding vol=='مقدمة' & 13 cover pages)
        page_records: list[tuple[int, str | None, int | None, str, str]] = []
        fn_stream: list[tuple[int, str]] = []

        for idx1, vol, page_num, raw_text, default_chapter in self.iter_author_pages(
            skip_non_author=False
        ):
            if vol == "مقدمة":
                continue
            body, fn_raw = split_risalah_page(raw_text)
            if is_risalah_cover_page(vol, page_num, body, book_short_title_norm="السنن"):
                continue
            page_records.append((idx1, vol, page_num, body, default_chapter))
            fn_stream.append((idx1, fn_raw))

        fn_map = stitch_risalah_footnotes(fn_stream, marker_style="paren")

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

            # Strip end-of-volume colophons ('* * *' + 'تم الجزء ... من "سنن ابن ماجه" ...')
            b = COLOPHON_STAR_LINE_RE.sub("", body)
            b = COLOPHON_TAIL_RE.sub("", b).strip()
            if not b:
                continue

            b = LEADING_DIGIT_DIAC_RE.sub(r"\1\2", b)
            b = INNER_DIGIT_DIAC_RE.sub(r"\1\2", b)

            # Turn inline <span data-type="title"> (+ optional trailing '(١)') into sentinel lines
            def _span_to_sentinel(m: re.Match[str]) -> str:
                attrs, inner, trail_fn = m.group(1), m.group(2), m.group(3)
                if trail_fn:
                    for k in extract_page_markers_from_text(trail_fn, idx1, fn_map, marker_style="paren"):
                        title_fn_keys.add(k)
                inner_markers = extract_page_markers_from_text(inner, idx1, fn_map, marker_style="paren")
                for k in inner_markers:
                    title_fn_keys.add(k)
                title_clean = clean_raw_markup(inner, preserve_newlines=False)
                if inner_markers:
                    title_clean = strip_body_footnote_markers(
                        title_clean, paren_marker_nums={k[1] for k in inner_markers}
                    ).strip()
                if not title_clean:
                    return "\n"
                lm = DATA_LEVEL_RE.search(attrs)
                lvl = int(lm.group(1)) if lm else _infer_title_level(idx1, title_clean, meta_page_levels)
                return f"\n@@TITLE:{lvl}:{title_clean}@@\n"

            b = TITLE_SPAN_FULL_RE.sub(_span_to_sentinel, b)
            # Split all inline hadith starts onto their own line (2,526+ occurrences in Ibn Majah!)
            b = INLINE_HADITH_SPLIT_RE.sub(r"\1\n\2", b)

            page_lines = [ln.strip() for ln in b.splitlines() if ln.strip()]
            for li, ls in enumerate(page_lines):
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

                # Recover an unnumbered hadith starting cleanly at top of a page right after the
                # preceding hadith closed with a period/footnote (e.g. p904 '#1293' after '#1292'!)
                if (
                    li == 0
                    and current is not None
                    and current.line_records
                    and re.search(r"(?:\([٠-٩0-9]{1,2}\)\.?|\.|\"|»)\s*$", current.line_records[-1][1])
                    and re.match(r"^(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا)\s+", normalize_ar(ls))
                    and not re.match(r"^(?:حدثنا|حدثني)\s+(?:به|بمثله|نحوه)", normalize_ar(ls))
                ):
                    new_num = current.raw_num + 1
                    rest_text = ls
                else:
                    m_star = STAR_NUM_LINE_RE.match(ls)
                    if m_star:
                        new_num = int(m_star.group(1).translate(ARABIC_CHAR_MAP))
                        rest_text = m_star.group(2).strip()
                    else:
                        m_sp = STRAY_PUNCT_NUM_LINE_RE.match(ls)
                        if m_sp:
                            new_num = int(m_sp.group(1).translate(ARABIC_CHAR_MAP))
                            rest_text = m_sp.group(2).strip()
                        else:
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
                                    m_dash = DASH_NUM_LINE_RE.match(ls)
                                    if m_dash:
                                        cand_rest = m_dash.group(2).strip()
                                        cand_norm = normalize_ar(cand_rest)
                                        if not CHAPTER_TITLE_NORM_RE.match(cand_norm):
                                            new_num = int(m_dash.group(1).translate(ARABIC_CHAR_MAP))
                                            m_am = AFTER_DASH_MARGINAL_RE.match(cand_rest)
                                            if m_am:
                                                new_sub = " (م)"
                                                rest_text = m_am.group(1).strip()
                                            else:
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

        # Pass 3: Monotonic typo repair on printed/OCR hadith numbers (942->945, 1485->1458)
        _repair_monotonic_typos(blocks)

        # Pass 4: Pre-separate body vs remark lines & collect exact per-line footnote references
        split_blocks: list[
            tuple[
                _RawBlock,
                list[tuple[int, str]],
                list[tuple[int, str]],
                list[tuple[int, int]],
                list[tuple[int, int]],
                dict[int, set[int]],
            ]
        ] = []
        claimed_fn_keys: set[tuple[int, int]] = set(title_fn_keys)

        for blk in blocks:
            body_lns, remark_lns = _separate_ibnmajah_remarks_lines(blk.line_records)
            body_refs: list[tuple[int, int]] = []
            remark_refs: list[tuple[int, int]] = []
            line_marker_nums: dict[int, set[int]] = {}

            for p_idx, ln in body_lns:
                refs = extract_page_markers_from_text(ln, p_idx, fn_map, marker_style="paren")
                if refs:
                    line_marker_nums.setdefault(p_idx, set()).update(r[1] for r in refs)
                for r in refs:
                    if r not in body_refs:
                        body_refs.append(r)
                        claimed_fn_keys.add(r)

            for p_idx, ln in remark_lns:
                refs = extract_page_markers_from_text(ln, p_idx, fn_map, marker_style="paren")
                if refs:
                    line_marker_nums.setdefault(p_idx, set()).update(r[1] for r in refs)
                for r in refs:
                    if r not in remark_refs:
                        remark_refs.append(r)
                        claimed_fn_keys.add(r)

            split_blocks.append((blk, body_lns, remark_lns, body_refs, remark_refs, line_marker_nums))

        # Recover any orphan unclaimed page footnote (1) if a hadith has zero body_refs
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

        for blk, body_lns, remark_lns, body_refs, remark_refs, line_marker_nums in split_blocks:
            hadith_num_str = f"{blk.raw_num}{blk.sub_num}" if blk.sub_num else str(blk.raw_num)

            # Strip ONLY the exact matched footnote marker numbers per page (protects Quranic ﴿...(١)...﴾!)
            clean_body_lines = [
                strip_body_footnote_markers(ln, paren_marker_nums=line_marker_nums.get(p_idx))
                for p_idx, ln in body_lns
            ]
            clean_remark_lines = [
                strip_body_footnote_markers(ln, paren_marker_nums=line_marker_nums.get(p_idx))
                for p_idx, ln in remark_lns
            ]
            hadith_body = "\n".join(ln for ln in clean_body_lines if ln.strip()).strip()
            compiler_remark = "\n".join(ln for ln in clean_remark_lines if ln.strip()).strip()

            # Grade strictly from the hadith's OWN body footnotes first!
            body_fn_texts = [fn_map[k] for k in body_refs if k in fn_map]
            verdict = classify_arnaut_verdict(
                body_fn_texts,
                compiler_name="ابن ماجه",
                compiler_remark=compiler_remark,
                prev_verdict=last_verdict,
            )
            if verdict.grade_tier == "unknown" and remark_refs:
                rem_fn_texts = [fn_map[k] for k in remark_refs if k in fn_map]
                rem_verdict = classify_arnaut_verdict(
                    rem_fn_texts,
                    compiler_name="ابن ماجه",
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

            sahabi_name, matn_original, inherited_chain = _extract_ibnmajah_sahabi_and_matn(
                hadith_body,
                prev_sahabi=prev_sah,
                same_chapter_as_prev=same_ch_prev,
            )
            # Marginal '(م)' continuation starting directly with 'وقال رسول الله ﷺ' (#3660 (م))
            if (
                not sahabi_name
                and blk.sub_num == " (م)"
                and same_ch_prev
                and prev_sah
                and re.match(r"^و?قال\s+(?:رسول\s+الله|النبي)\b", normalize_ar(matn_original))
            ):
                sahabi_name = prev_sah
                inherited_chain = True

            narration_type = _classify_narration_type(
                matn_orig=matn_original,
                sahabi_name=sahabi_name,
                raw_block=hadith_body,
                verdict=verdict,
                inherited_marfu=(inherited_chain and same_ch_prev and prev_was_marfu),
            )
            if blk.sub_num == " (م)" and inherited_chain and narration_type == "muallaq":
                narration_type = "marfu"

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

    passed, _ = run_book_gate(98138)
    raise SystemExit(0 if passed else 2)
