"""Isolated Stage A parser for Musnad al-Imam Ahmad ibn Hanbal (turath_id=25794, rank 08).

Edition: Mu'assasat al-Risalah (50 vols; 45 text vols + 5 index vols, 1421 AH / 2001 CE),
edited by Shu'ayb al-Arna'ut, Adil Murshid, et al., supervised by Dr. Abd Allah al-Turki.
Relies on p_risalah_base.py for Wave-2 footnote splitting, multi-page stitching
(marker_style='paren' with Quranic ﴿...﴾ protection), and Shu'ayb al-Arna'ut grading.

Key empirical adaptations documented in 08_25794_ahmad_structure_report.md:
  - Explicitly skips 253 non-content pages across all 45 vols (meta.indexes.non_author=[]):
    Vol-1 intro (p1..p152), 100 per-volume covers / manuscript lists / symbol legend (p2012) /
    Vol-12 intro (p5585-p5586) / Sindi Sahabi bios / blank-bismillah covers, and Vol-39
    electronic errata notice (p20148).
  - Strips 1,837 dot-filler pages ('. . . . .') and 12 end-of-Musnad colophon tails
    ('آخِرُ مُسْنَدِ ...', 'هَذَا آخِرُ مُسْنَدِ ...', '[آخر مسند ...]').
  - Resolves all 635 <span data-type="title"> tags missing data-level via meta.indexes.headings (100%).
  - Full 27,647/27,647 (100.00%) numbering accountability: standard 'N -' (including 15,177+ inline
    starts), Zawa'id Abdullah ('•', '(•)'), Wijadat ('°'), Abdullah-from-father-and-other ('*'),
    double-symbol headers ('°•', '°*'), slash sub-numbers (incl. '11073/ب'), marginal 'N م -',
    compound '9936، 9937 -', no-dash '#1981/#5831', stray leading '"' / '(١)', 8 monotonic OCR
    repairs, and recovery of the 3 unnumbered hadiths (#5632, #9126, #18028).
  - Footnote typo preprocessing ('(١١ ', '(١٢ ', squished inline next-marker, repeated/misnumbered
    markers like p930 & p2034) + safe next-page spillover recovery (e.g. p1827 -> p1828) +
    two-pass same-book cross-reference grading ('تقدم برقم', 'سيأتي برقم', 'هو مكرر (N)', 'انظر ما قبله').
  - Strict Collective Musnad exclusion ('مسند المكيين/الشاميين/الأنصار/القبائل/النساء/أحاديث رجال...')
    so collective/unnamed headings NEVER leak into sahabi_name fallback.
  - Inline single-line isnad stripper tailored for Musnad Ahmad (98.7% inline layout), cleanly
    distinguishing Zawa'id Abdullah & al-Qati'i opening chains from trailing compiler/transmitter remarks
    (while strictly protecting Caliph 'قال أبو بكر:' and narrative 'قال أبي:').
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
    extract_cross_ref_hadith_num,
    extract_page_markers_from_text,
    split_risalah_page,
    stitch_risalah_footnotes,
    strip_body_footnote_markers,
)

# Inline HTML title spans (with optional trailing paren footnote marker)
TITLE_SPAN_FULL_RE = re.compile(
    r'<span\s+data-type="title"([^>]*)>(.*?)</span>(\s*\([٠-٩0-9]{1,2}\)\s*\.?)?',
    re.DOTALL | re.IGNORECASE,
)
DATA_LEVEL_RE = re.compile(r'data-level="(\d+)"', re.IGNORECASE)
LEADING_DIGIT_DIAC_RE = re.compile(r"(?m)^([ \t]*)[\u064B-\u065F\u0670]+([٠-٩0-9]+)")
INNER_DIGIT_DIAC_RE = re.compile(r"(?m)^([ \t]*[٠-٩0-9]+)[\u064B-\u065F\u0670]+([٠-٩0-9]+\s*[-–—])")

# End-of-Musnad colophon tails (e.g. p219, p424, p2487, p3361, p5563, p5582, p8319, p10657, p14581, p17337, p17544)
END_OF_MUSNAD_LINE_RE = re.compile(
    r"(?m)^\s*[\[\"\(\s]*(?:ه[\u064B-\u065F]*ذ[\u064B-\u065F]*ا\s+)?"
    r"آخ[\u064B-\u065F]*ر[\u064B-\u065F]*\s+(?:م[\u064B-\u065F]*س[\u064B-\u065F]*ن[\u064B-\u065F]*د|أ[\u064B-\u065F]*ح[\u064B-\u065F]*اد[\u064B-\u065F]*ي[\u064B-\u065F]*ث)[^\n]*$"
)
END_OF_MUSNAD_INLINE_RE = re.compile(
    r'(?:(?<=[\"\)\.»!؟])\s+)'
    r'(?:[\[\"]\s*)?(?:ه[\u064B-\u065F]*ذ[\u064B-\u065F]*ا\s+)?'
    r'آخ[\u064B-\u065F]*ر[\u064B-\u065F]*\s+(?:م[\u064B-\u065F]*س[\u064B-\u065F]*ن[\u064B-\u065F]*د|أ[\u064B-\u065F]*ح[\u064B-\u065F]*اد[\u064B-\u065F]*ي[\u064B-\u065F]*ث)[^\n]*$'
)

# Fast inline hadith split (15,177+ occurrences; supports •, (•), °, *, double symbols, slash, marginal, compound)
INLINE_HADITH_SPLIT_RE = re.compile(
    r"([\.\)\"»؟!\]])\s+"
    r"((?:(?:\(•\)|[•°\*\"])\s*){0,2}[٠-٩0-9]{1,5}"
    r"(?:\s*(?:/\s*[٠-٩0-9أبج]|[\(\s]*م[\)\s]*|\(\s*[٠-٩0-9]{1,2}\s*\)|،\s*[٠-٩0-9]{1,5}))?\s*[-–—]\s*"
    r"(?:\(\s*م\s*\)\s*)?"
    r"(?:\[?\s*ق[\u064B-\u065F]*ال|ح[\u064B-\u065F]*د[\u064B-\u065F]*ث|"
    r"أ[\u064B-\u065F]*خ[\u064B-\u065F]*ب|أ[\u064B-\u065F]*ن[\u064B-\u065F]*ب|"
    r"ع[\u064B-\u065F]*ن\s|س[\u064B-\u065F]*م[\u064B-\u065F]*ع[\u064B-\u065F]*ت\s|"
    r"و[\u064B-\u065F]*ج[\u064B-\u065F]*د[\u064B-\u065F]*ت|ق[\u064B-\u065F]*ر[\u064B-\u065F]*أ[\u064B-\u065F]*ت|"
    r"و[\u064B-\u065F]*ح[\u064B-\u065F]*د[\u064B-\u065F]*ث|و[\u064B-\u065F]*ق[\u064B-\u065F]*ال|"
    r"و[\u064B-\u065F]*س[\u064B-\u065F]*م[\u064B-\u065F]*ع[\u064B-\u065F]*ت|و[\u064B-\u065F]*ذ[\u064B-\u065F]*ك[\u064B-\u065F]*ر|"
    r"\"|\(\s*[٠-٩0-9]{1,2}\s*\)))"
)
# Narrow split for '#26404' right after 'قَالَ:' on p22098
INLINE_AFTER_QALA_COLON_RE = re.compile(
    r"(ق[\u064B-\u065F]*ال[\u064B-\u065F]*\s*:)\s+([٠-٩0-9]{4,5}\s*[-–—]\s*ح[\u064B-\u065F]*د[\u064B-\u065F]*ث)"
)

# Line-level hadith header matchers
STRAY_LEAD_BEFORE_NUM_RE = re.compile(
    r'^(?:"|\([٠-٩0-9]{1,2}\)\s*)(?=[٠-٩0-9]{4,5}\s*[-–—])'
)
COMPOUND_NUM_LINE_RE = re.compile(
    r"^\s*([٠-٩0-9]{1,5})\s*[،,]\s*([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$"
)
SYM_NUM_LINE_RE = re.compile(
    r"^\s*((?:(?:\(•\)|[•°\*])\s*){1,2})([٠-٩0-9]{1,5})"
    r"(?:\s*/\s*([٠-٩0-9أبج]{1,2})|\s*(م)|\s*(\([٠-٩0-9]{1,2}\)))?\s*[-–—]\s*(.*)$"
)
SLASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*/\s*([٠-٩0-9أبج]{1,2})\s*[-–—]\s*(.*)$")
MARGINAL_M_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*[\(\s]*(م)[\)\s]*[-–—]\s*(.*)$")
DASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$")
NODASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s+(.*)$")

ISNAD_STARTER_NORM_RE = re.compile(
    r"^(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|انباني|وحدثنا|واخبرنا|سمعت|عن |قال |وجدت في كتاب|قرات علي)"
)
CHAPTER_TITLE_NORM_RE = re.compile(r"^(?:باب\b|كتاب\b|مسند\b|تتمه مسند\b)")
STANDALONE_MUSNAD_BANNER_RE = re.compile(
    r"^(?:تتمه\s+مسند|بقيه\s+مسند|مسند\s+|باسم\s+الله|بسم\s+الله\s+الرحمن\s+الرحيم|"
    r"رب\s+يسر\s+واعن|وصلي\s+الله\s+علي\s+محمد|هذه\s+الاحاديث\s+زيادات\s+عبد\s+الله|"
    r"حديث\s+ابي\s+المنذر\s+ابي\s+بن\s+كعب)"
)

# Collective / regional / tribal / unnamed Musnad headings that MUST NEVER enter sahabi_name fallback!
COLLECTIVE_HEADING_RE = re.compile(
    r"(?:العشره|الخلفاء|اهل\s+البيت|بني\s+هاشم|المكثرين|المكيين|المدنيين|"
    r"الشاميين|الكوفيين|البصريين|الانصار\b(?!ي)|النساء|القبايل|المبشرين|"
    r"الصحابه\s+بعد|الملحق|المستدرك|احاديث\s+رجال|احاديث\s+عده|احاديث\s+|"
    r"مسانيد|\bرجل\b|\bرجال\b|\bامراه\b|\bعده\s+من|\bجماعه\b|\bوفد\b|"
    r"\bبعض\s+اصحاب|\bناس\s+من|\bقوم\s+من|\bشيخ\s+من|\bاعرابي\b|\bغلام\b|"
    r"\bعجوز\b|\bجاريه\b|غير\s+مسمي|من\s+لم\s+يسم|\bمجهول|\bمبهم|"
    r"\bوالد\s+|\bابناء\s+|\bاخوه\s+|زياده\s+في\s+مسند|زيادات\s+عبد\s+الله|الزيادات|مقدمات)"
)
INDIVIDUAL_HEADING_PREFIX_RE = re.compile(
    r"^(?:زياده\s+في\s+|و?من\s+|بقيه\s+|تمام\s+|تتمه\s+|باقي\s+|ومما\s+اسند\s+)?"
    r"(?:مسند\s+|حديث\s*:?\s*)?"
)

# Leading Zawa'id Abdullah / Wijadah / al-Qati'i opening prefixes (stripped as part of opening isnad)
LEADING_ZAWAID_PREFIX_RE = re.compile(
    r"^(?:\[\s*)?(?:و\s*)?(?:"
    r"قال\s+(?:عبد\s+الله(?:\s+بن\s+احمد)?|ابو\s+عبد\s+الرحمن|ابن\s+مالك|ابو\s+بكر\s+(?:بن\s+مالك|القطيعي))"
    r"(?:\s*\([٠-٩0-9]{1,2}\))?\s*\]?\s*:?\s*"
    r"(?:(?:وجدت\s+في\s+كتاب\s+ابي(?:\s+بخط\s+يده)?|قرات\s+علي\s+ابي(?:\s+حدثك)?)\s*[,،:\s]*)?|"
    r"(?:قال\s*:\s*)?وجدت\s+في\s+كتاب\s+ابي(?:\s+بخط\s+يده)?\s*[,،:\s]*|"
    r"قرات\s+علي\s+ابي(?:\s+حدثك)?\s*[,،:\s]*)"
    r"(?=(?:و\s*)?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|سمعت|عن\s|قال\s+ابي\s*:\s*حدثن|ان\s))"
)

# Trailing post-matn remarks by Abdullah ibn Ahmad, Abu Abd al-Rahman, al-Qati'i, or guarded Imam Ahmad ('قال أبي:')
# STRICTLY NEVER matches Caliph 'قال أبو بكر:' or narrative 'قال أبي: فحدثت به...'!
AHMAD_REMARK_LINE_UNVOC_RE = re.compile(
    r"(?m)^\[?(?:و\s*)?(?:"
    r"قال\s+(?:عبد\s+الله(?:\s+بن\s+احمد)?|ابو\s+عبد\s+الرحمن|ابن\s+مالك|ابو\s+بكر\s+(?:القطيعي|بن\s+مالك))(?:\s*\([٠-٩0-9]{1,2}\))?\s*\]?\s*:"
    r"|قال\s+ابي\s*:\s*(?:و?قال\s+|و?حدثن|و?اخبرن|و?لم\s+يسمع|سالت\s+|سمعت\s+|معناه|اراد|يعني|هذا\s+(?:حديث|وهم|خطا)|ليس\s+))"
)
AHMAD_REMARK_INLINE_UNVOC_RE = re.compile(
    r"(?:[\.\!\؟\"»\)]\s+)"
    r"(\[?(?:و\s*)?(?:"
    r"قال\s+(?:عبد\s+الله(?:\s+بن\s+احمد)?|ابو\s+عبد\s+الرحمن|ابن\s+مالك|ابو\s+بكر\s+(?:القطيعي|بن\s+مالك))(?:\s*\([٠-٩0-9]{1,2}\))?\s*\]?\s*:"
    r"|قال\s+ابي\s*:\s*(?:و?قال\s+|و?حدثن|و?اخبرن|و?لم\s+يسمع|سالت\s+|سمعت\s+|معناه|اراد|يعني|هذا\s+(?:حديث|وهم|خطا)|ليس\s+)))"
)
# Exclude Abdullah/Qati'i lines that introduce a second chained Tahwil isnad right before the Matn
ZAWAID_ISNAD_CONTINUATION_UNVOC_RE = re.compile(
    r"^\[?(?:و\s*)?قال\s+(?:عبد\s+الله(?:\s+بن\s+احمد)?|ابو\s+عبد\s+الرحمن|ابن\s+مالك)\s*\]?\s*:\s*"
    r"(?:و?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|وجدت\s+في\s+كتاب\s+ابي|قرات\s+علي\s+ابي))"
)

# Chain-pointer with Ziyadah (inherits Sahabi & marfu from preceding hadith in same Musnad)
CHAIN_POINTER_ZIYADAH_UNVOC_RE = re.compile(
    r"^(?:(?:(?:حدثن[اي]|حدثثا|حاثنا|حد\s+ثنا|حدثت|قرات\s+علي|قري\s+علي|اخبرن[اي]|انبان[اي]|وحدثن[اي]|واخبرن[اي]|قال\s*:?\s*حدثن[اي])[\s\S]{0,220}?)?"
    r"(?:وبهذا\s+الاسناد|بهذا\s+الاسناد|في\s+هذا\s+الاسناد|بمثل\s+هذا\s+الاسناد|باسناده(?:\s+بلا\s+اخبار)?(?:\s+ومعناه|\s+ونحوه|\s+في\s+هذا\s+الحديث|\s+بهذا)?|"
    r"باسناد\s+[^\n،:]{2,30}(?:\s+ومعناه)?|"
    r"بهذا\s+الحديث(?:\s+بمعناه)?|بعض\s+هذا\s+الحديث|في\s+هذا\s+الحديث|في\s+هذه\s+القصه|"
    r"فذكر\s+هذا\s+الحديث\s+باسناده|فذكره(?:\s+من\s+[^\n:]{2,30})?)"
    r"(?:\s*[،,\.]?\s*(?:ومعناه|بمعناه|ونحوه|نحوه|بهذا|بمثله|مثله))?)"
    r"\s*[،,\.:؛\-\n]*\s*"
    r"((?:قال(?:\s+فيه|\s+في\s+[^\n:]{2,25})?|قالت|وقال(?:\s+في\s+اخره)?|فقيل|فقال|زاد(?:\s+[^\n:]{1,20})?|وزاد|الا\s+انه|غير\s+انه|ان\s+رسول|ان\s+النبي|فكان|فكانت|وكانت|فرفع|توضا|فتوضا|ومسح|ليس\s+فيه|:|\").*)$",
    re.DOTALL,
)

# Pure secondary-chain ref-only stubs (folded into preceding hadith's internal_takhrij)
REF_ONLY_END_RE = re.compile(
    r"(?:(?:بمثله|مثله|نحوه|بنحوه|بمعناه|معناه|المعني|بهذا\s+المعني|بمعناه\s+واسناده|"
    r"بهذا\s+الاسناد|بهذا\s+الحديث|بهذا\s+الخبر|باسناده\s+ومعناه|باسناده\s+ونحوه|"
    r"باسناده\s+مثله|باسناده\s+نحوه|نحو\s+هذا(?:\s+الحديث)?|مثل\s+هذا(?:\s+الحديث)?|"
    r"بمثل\s+حديث(?:\s+\S+){0,3}|بنحو\s+حديث(?:\s+\S+){0,3}|بمعني\s+حديث(?:\s+\S+){0,3}|"
    r"بمعني\s+هذا|بهذه\s+القصه|نحو\s+حديث(?:\s+\S+){0,3}|مثل\s+حديث(?:\s+\S+){0,3}|"
    r"بهذا|بمعناه\s+سواء|نحوه\s+سواء|مثله\s+سواء|"
    r"(?:فذكر|وذكر)\s+(?:الحديث|نحوه|مثله|معناه|مثل\s+معناه|هذا\s+الحديث)(?:\s+(?:باسناده|ومعناه))?|"
    r"(?:مثله|نحوه|معناه)\s+(?:باسناده|ومعناه|نحو\s+قوله)|"
    r"فذكره|وذكره|رفعه|ولم\s+يقل\s+عن\s+[^\n]{2,28}|"
    r"وساق\s+الحديث|عن\s+النبي\s+صلي\s+الله\s+عليه\s+وسلم|عن\s+رسول\s+الله\s+صلي\s+الله\s+عليه\s+وسلم)"
    r"(?:\s+(?:مختصرا|سواء|مرسلا|موقوفا|ولم\s+يرفعه|اتم\s+منه))?)\s*$"
)
ZIYADAH_IN_STUB_RE = re.compile(
    r"(?:غير\s+انه|الا\s+انه|الا\s+ان|وزاد|زاد\s+فيه|وزادت|وقال\s+فيه|وفيه\s*:|قال\s*:|فقال\s*:|"
    r"ولفظه|قالت\s*:|ليس\s+فيه\s+ذكر)"
)

# Qudsi & Prophetic anchors (applied AFTER replacing ﴿...﴾ with __QURAN__ and expanding ligatures!)
QURAN_PLACEHOLDER_RE = re.compile(r"﴿[^﴾]*﴾")
QUDSI_UNVOC_RE = re.compile(
    r"(?:يرويه\s+عن\s+ربه|فيما\s+يروي\s+عن\s+(?:الله|ربه)|فيما\s+يرويه\s+عن\s+(?:الله|ربه)|"
    r"(?<!كما )(?<!التي )(?<!الذي )(?<!ما قلت لكم )(?:قال|يقول)\s+الله\s+(?:تعالي|عز\s+وجل|تبارك\s+وتعالي|سبحانه\s+وتعالي)"
    r"(?!\s*(?:فيه|في\s+(?:كتابه|القران|الكتاب)|لنبيه)?\s*[\-–—:،«\"\sو]*(?:﴿|__QURAN__|في\s+القران|فلن\s+اكذب))|"
    r"(?<!ماذا )(?:قال|يقول)\s+ربكم\b(?!\s*[؟\?])|"
    r"(?<!كما )(?<!التي )(?<!الذي )قال\s+تبارك\s+وتعالي"
    r"(?!\s*(?:فيه|في\s+(?:كتابه|القران|الكتاب)|لنبيه)?\s*[\-–—:،«\"\sو]*(?:﴿|__QURAN__|في\s+القران|فلن\s+اكذب)))"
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

# Newline-Before-Sahabi line opener (when present)
SAHABI_LINE_START_UNVOC_RE = re.compile(
    r"^(?:و\s*)?(?:انه\s+سمع|انها\s+سمعت|انه\s+راي|انها\s+رات|عن|ان|سمعت|حدثتن[اي]|حدثن[اي]|اخبرتن[اي]|اخبرن[اي]|"
    r"قال|قالت|شهدت|اتيت|رايت|سالت|خطبنا|خطب)\s+"
    r"([^\n،:؛\"\(\-﴿]{2,55}?)"
    r"(?=(?:\s*[\uFD41-\uFD45\uFD4D]|\s+رضي\s+الله\s+عن(?:ه|ها|هما|هم|هن))?"
    r"(?:\s*[-–—\(][^\n]{1,40}[-–—\)])?"
    r"\s*(?:،\s*)?(?::|﴿|\bقال\b|\bقالت\b|\bقالا\b|\bيقول\b|\bتقول\b|\bان\s|\bانه\s|\bانها\s|\bانهما\s|\bعن\s+(?:النبي|رسول\s+الله)|"
    r"\bيحدث|\bتحدث|\bسمع\s|\bسمعت\s|\bراي\s|\bرايت\s|\bكان\s|\bكانت\s|\bصلي\s|\bصلت\s|\bنهي\s|\bامر\s|\bسئل\s|\bسئلت\s|"
    r"\bسال\s|\bسالت\s|\bدخل\s|\bدخلت\s|\bخرج\s|\bخرجت\s|\bاتي\s|\bاتت\s|\bاتيت\s|\bجاء\s|\bجاءت\s|\bقدم\s|\bقدمت\s|"
    r"\bتوضا\s|\bكنت\s|\bكنا\s|\bاخبر\s|\bاخبرت\s|\bاخبرته|\bحدثه|\bحدثها|\bارسل\s|\bارسلت\s|\bبعث\s|\bبعثت\s|"
    r"\bبمعني|\bبهذا|\bبمثله|\bنحوه|\bبنحوه|\bمثله|\bيرفعه|\bرفعه|\bفي\s+حديث|\bقيل\s+له))"
)

ISNAD_ONLY_LINE_NORM_RE = re.compile(
    r"^(?:حدثنا|حدثني|حدثثا|حاثنا|حد\s+ثنا|حدثت\b|حدثناه|و?قد\s+حدثنا|اخبرنا|اخبرني|انبانا|انباني|"
    r"وحدثنا|وحدثني|واخبرنا|واخبرني|و?قرات\s+علي|قري\s+علي|وجدت\s+في\s+كتاب|كتب\s+الي|"
    r"و?باسناده|و?بهذا\s+الاسناد|و?قال\s+(?:عبد\s+الله|ابو\s+عبد\s+الرحمن|ابن\s+مالك|ابي\s+في\s+حديثه)|"
    r"و?قال(?:\s+\S+){0,4}\s*[:,،]?\s*(?:و?حدثن[اي]|و?اخبرن[اي]|و?انبان[اي]|عن\s)|"
    r"و?عن\s|\S+(?:\s+\S+){0,2}\s*[،,]?\s*عن\s+\S+(?:\s+\S+){0,2}\s*[،,]?\s*عن\s|"
    r"سمعت\s+\S+\s+يحدث|وسمعت\s+\S+\s+يحدث)"
)
PURE_ISNAD_TAIL_LINE_NORM_RE = re.compile(r"^(?:عن\s+[^\.\":]{2,65})$")

NON_SAHABI_WORDS_RE = re.compile(
    r"^(?:النبي|رسول الله|نبي الله|الله|ربه|صلاه|صيام|زكاه|حج|وضوء|غسل|نكاح|طلاق|بيع|"
    r"التمر|الزبيب|قوله|حديث|حديث ابي|باب|شيء|رجلين|الناس|القوم|اهل الجاهليه|قصتهم|قصته|قصتها|اسالك|ما |ان |لا |"
    r"الجمعه|العيد|الوتر|القنوت|الاذان|الاقامه|الطهاره|الماء|الدعاء|الصلاه|الزكاه|الصوم|هذا الحديث)$"
)
NON_SAHABI_VERB_IN_NAME_RE = re.compile(
    r"\b(?:اختصما|تخاصما|يستشئمون|يكرهان|يروي|يقولون|كانا|كانوا|انهما|انهم|سالت|فسالنا|فاعجبني|فقلت|"
    r"اشتري|نفست|اخذ|اتت|اتي|جاءت|جاء|رفعت|اصاب|وجدت|اهدت|نذر|وقع في|تشتري|استحمت|اغتسلت|اسالك|يزعم|قرا)\b"
)
NARRATIVE_SUBJECT_START_RE = re.compile(
    r"^(?:رجلا|امراه|جاريه|اعرابيا|غلاما|صبيا|يهوديا|نصرانيا|شيخا|شابا|عبدا|ناسا|قوما)\b"
)
DANGLING_SAHABI_TAIL_RE = re.compile(
    r"(?:^|\s)(?:الي|في|من|علي|ل|ب|من اصحاب|من ازواج|من نساء|لابن)$"
)
EARLY_CUT_MATN_ISNAD_RE = re.compile(
    r"^(?:و?قال(?:\s+\S+){0,4}\s*[:,،]?\s*(?:و?حدثن[اي]|و?اخبرن[اي]|و?انبان[اي]|عن\s)|"
    r"و?عن\s+\S+(?:\s+\S+){0,2}\s*[،,]?\s*عن\s)"
)
VOCALIZED_TARADDI_RE = re.compile(
    r"\s*ر[\u064B-\u065F]*ض[\u064B-\u065F]*[يى][\u064B-\u065F]*\s+"
    r"ا?ل[\u064B-\u065F]*ل[\u064B-\u065F]*ه[\u064B-\u065F]*\s+"
    r"(?:ت[\u064B-\u065F]*ع[\u064B-\u065F]*ا?ل[\u064B-\u065F]*[يى][\u064B-\u065F]*\s+)?"
    r"ع[\u064B-\u065F]*ن[\u064B-\u065F]*(?:ه[\u064B-\u065F]*ا|ه[\u064B-\u065F]*م[\u064B-\u065F]*ا|ه[\u064B-\u065F]*م|ه[\u064B-\u065F]*ن|ه[\u064B-\u065F]*)\s*"
)
VOCALIZED_AN_NABI_TAIL_RE = re.compile(
    r"[،,\s]+(?:ع[\u064B-\u065F]*ن[\u064B-\u065F]*|أ[\u064B-\u065F]*ن[\u064B-\u065F]*)\s+"
    r"(?:ا?ل[\u064B-\u065F]*ن[\u064B-\u065F]*ب[\u064B-\u065F]*ي[\u064B-\u065F]*|"
    r"ر[\u064B-\u065F]*س[\u064B-\u065F]*و?ل[\u064B-\u065F]*\s+ا?ل[\u064B-\u065F]*ل[\u064B-\u065F]*ه[\u064B-\u065F]*).*$"
)
AHMAD_EXTERNAL_BOOK_BEFORE_REF_RE = re.compile(
    r"(?:البخاري|مسلم|ابو داود|ابي داود|الترمذي|ابن ماجه|النسايي|الدارمي|ابي يعلي|"
    r"البزار|ابن حبان|الحاكم|الطبراني|البيهقي|عبد الرزاق|ابن ابي شيبه|العلل|المغني)"
)
AHMAD_CROSS_REF_NUM_RE = re.compile(
    r"(?:(?:سلف|تقدم|مضي|سياتي|سيرد|ياتي)[^\.]{0,95}?(?:برقم|رقم|الروايه|الروايتين|مسند\s+[^\(\.]{2,35})|"
    r"(?:وهو\s+|هو\s+)?مكرر(?:\s+(?:الحديث|الروايه|الروايتين|ما\s+سلف\s+برقم|ما\s+تقدم\s+برقم))?|"
    r"(?:وانظر|انظر)[^\.]{0,45}?(?:برقم|الحديث|الروايه)?)\s*\(\s*([0-9]{1,5})\s*\)"
)
AHMAD_PREV_REF_RE = re.compile(
    r"(?:مكرر\s+(?:ما قبله|الذي قبله|سابقه)|في الذي قبله|باسناد سابقه|انظر ما قبله|انظر الحديث السالف)"
)
LEADING_PROPHET_ACTION_VERB_RE = re.compile(
    r"(?:^|[\s،,:؛])((?:و|ف)?(?:نهي|نهانا|امر|امرنا|صلي|دخل|خرج|جاء|اتي|اتانا|قال|كان|سمعت|رايت|"
    r"سالت|خطب|قضي|بعث|توضا|مسح|قرا|رفع|سجد|ركع|دعا|استسقي|صام|افطر|حج|اعتمر|طاف|رمي|ذبح|نحر|"
    r"سئل|سلم|ضرب|اخذ|اعطي|بعثنا|خرجنا|صلينا|كنا مع|اتيت|شهدت|قدم|نزل|كان بين|لعن|حرم|احل|رخص|"
    r"فرض|سن|علمنا|ارانا|حدثنا|اخبرنا))\s+$"
)

DIAC_CHAR_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u200B-\u200F\uFEFF]")


def _map_clean_pos_to_orig(orig: str, target_clean_idx: int, *, include_diac: bool = False) -> int:
    clean_pos = 0
    i = 0
    n = len(orig)
    while i < n and clean_pos < target_clean_idx:
        if not DIAC_CHAR_RE.match(orig[i]):
            clean_pos += 1
        i += 1
    if include_diac:
        while i < n and DIAC_CHAR_RE.match(orig[i]):
            i += 1
    return i


def _clean_sahabi(name: str) -> str:
    s = clean_raw_markup(name, preserve_newlines=False)
    s = re.sub(r"[\uFD40-\uFDFF]", "", s)
    s = VOCALIZED_TARADDI_RE.sub("", s)
    s = re.sub(r"\s*[-–—]\s*(?:يعني|وهو|وهي|قال|رجل)[^-–—]*$", "", s)
    s = re.sub(r"\s+", " ", s).strip(" ،,:؛.-ـ«»\"'()[]﴿﴾")
    s = VOCALIZED_AN_NABI_TAIL_RE.sub("", s).strip(" ،,:؛.-ـ")
    s = re.sub(
        r"\s+(?:في\s+هذا\s+(?:الخبر|الحديث)|عن\s+هذا\s+القول|"
        r"ح[\u064B-\u065F]*د[\u064B-\u065F]*ث[\u064B-\u065F]*ت[\u064B-\u065F]*ه|"
        r"ح[\u064B-\u065F]*ي[\u064B-\u065F]*ن\s+.*|ف[\u064B-\u065F]*ي\s+أ[\u064B-\u065F]*ن[\u064B-\u065F]*ا[\u064B-\u065F]*س.*)$",
        "",
        s,
    ).strip(" ،,:؛.-ـ")
    if "." in s or "؟" in s or "﴿" in s:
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
    if (
        NON_SAHABI_WORDS_RE.match(sn)
        or NON_SAHABI_VERB_IN_NAME_RE.search(sn)
        or NARRATIVE_SUBJECT_START_RE.match(sn)
        or DANGLING_SAHABI_TAIL_RE.search(sn)
    ):
        return ""
    if re.match(r"^(?:صلاه|صيام|التمر|حديث|حديثا|رجلين|الناس|ان اهل|انه|انها|انما|من |لا |قد |كان |لما |اذا |ليس )\b", sn):
        return ""
    return s[:80]


def _extract_individual_sahabi_from_chapter(chapter_ar: str) -> str:
    """Return a clean individual Sahabi name from leaf heading, STRICTLY excluding collective Musnads."""
    if not chapter_ar:
        return ""
    leaf = chapter_ar.split(" > ")[-1].strip()
    leaf_clean = re.sub(r"[\uFD40-\uFDFF]", "", leaf)
    leaf_clean = VOCALIZED_TARADDI_RE.sub("", leaf_clean)
    leaf_clean = VOCALIZED_AN_NABI_TAIL_RE.sub("", leaf_clean)
    leaf_clean = re.sub(r"\s*\([٠-٩0-9]{1,2}\)\s*", " ", leaf_clean).strip(" ،,:؛.-ـ\"'[]()")
    leaf_norm = normalize_ar(leaf_clean)
    if not leaf_norm or COLLECTIVE_HEADING_RE.search(leaf_norm):
        return ""
    # Strip leading 'مسند ' / 'بقية مسند ' / 'حديث ' / 'ومن مسند ' / 'زيادة في حديث '
    stripped_unvoc = INDIVIDUAL_HEADING_PREFIX_RE.sub("", strip_diacritics(leaf_clean).translate(ARABIC_CHAR_MAP)).strip()
    if not stripped_unvoc or COLLECTIVE_HEADING_RE.search(normalize_ar(stripped_unvoc)):
        return ""
    # Map prefix cut back to vocalized leaf_clean
    cut_pos = len(strip_diacritics(leaf_clean).translate(ARABIC_CHAR_MAP)) - len(stripped_unvoc)
    orig_cut = _map_clean_pos_to_orig(leaf_clean, max(0, cut_pos))
    cand = leaf_clean[orig_cut:].strip(" ،,:؛.-ـ\"'[]()")
    # Strip trailing glosses like 'واسمها نسيبة', 'وهو ...', 'أخت ميمونة', 'امرأة ...'
    cand = re.sub(r"\s+(?:واسم[ها]?|وهو|وهي|امرأ[ةه]|أخت|مولاة|مولى)\s+.*$", "", cand).strip(" ،,:؛.-ـ")
    return _clean_sahabi(cand)


def _is_ahmad_non_content_page(idx1: int, vol: str | None, page_num: int | None, body: str) -> bool:
    """Skip Vol-1 intros (p1..p152), per-vol covers/manuscript lists/bios across vols 2..45, and p20148 errata."""
    if idx1 < 153:
        return True
    b_nospan = TITLE_SPAN_FULL_RE.sub("", body)
    bn = normalize_ar(b_nospan).strip()
    if "استدراكان في ج" in bn and len(bn) < 120:
        return True
    has_span = "<span" in body.lower()
    if vol and vol != "1" and (page_num is None or page_num <= 11):
        if any(
            k in bn
            for k in (
                "حقوق الطبع",
                "جميع الحقوق",
                "موسسه الرساله",
                "الموسوعه الحديثيه",
                "اشرف علي تحقيقه",
                "حقق هذا الجزء",
                "يمنع طبع",
                "الطبعه الاولي",
                "النسخ الخطيه المعتمده",
                "النسخ المعتمده في تحقيق",
                "اعتمد في تحقيق هذا",
                "اعتمدنا في تحقيق",
                "الرموز المستعمله في زيادات",
                "بقلم السندي",
                "بقلم: السندي",
                "ترجمه انس بن مالك",
                "مقدمه التحقيق",
                "وهذه القطعه لم يذكر تاريخ نسخها",
            )
        ):
            return True
        if not has_span and bn in ("", "بسم الله الرحمن الرحيم"):
            return True
        if not has_span and re.match(r"^مسند\s+الامام\s+احمد", bn):
            return True
    return False


def _preprocess_ahmad_footnote(fn_raw: str) -> str:
    """Fix rare Turath OCR typos inside Musnad Ahmad footnotes before stitching:
    - '(١١ لفظة...', '(١٢ لفظ...', '(١٤ لفظ...' -> '(١)', '(٢)', '(٤)'
    - '٢١) في ...', '٣) إسناده...' -> '(٢)', '(٣)'
    - Squished inline '(٢) إسناده صحيح...' / '(٤) لفظة: ...' onto its own line
    - Repeated identical markers on one page like p930 '(١),(٣),(٣),(٣)' -> '(١),(٢),(٣),(٤)'
    - Misread opening '(٥)' before '(٢),(٣)' like p2034 -> '(١),(٢),(٣)'
    """
    if not fn_raw:
        return ""
    s = re.sub(
        r"(?m)^([ \t]*)\([١1]([١-٩1-9])(?=\s+(?:إسناد|حديث|رجاله|صحيح|حسن|ضعيف|أثر|قوله|قولها|لفظ|في |كذا|تحرف|تصحف|سقط|أي|قال ))",
        r"\1(\2)",
        fn_raw,
    )
    s = re.sub(
        r"(?m)^([ \t]*)([١-٩1-9])[١1]?\)(?=\s+(?:إسناد|حديث|رجاله|صحيح|حسن|ضعيف|أثر|قوله|قولها|لفظ|في |كذا|تحرف|تصحف|سقط|أي|قال ))",
        r"\1(\2)",
        s,
    )
    # Split squished inline footnote markers like '... . (٤) لفظة: ...' or '... . (٢) إسناده صحيح'
    s = re.sub(
        r"([\.\s])\(([٢-٩2-9])\)(?=\s+(?:إسناده|إسناد |حديث (?:صحيح|حسن|ضعيف)|صحيح[،\s]|حسن[،\s]|ضعيف[،\s]|"
        r"رجاله ثقات|قوله:|قولها:|لفظة|لفظ |في \(|في هامش|على حاشية|تحرف|تصحف|سقط|كذا|أي:|قال السندي|هو مكرر|وهو مكرر))",
        r"\1\n(\2)",
        s,
    )
    # Normalize sequence typos on line-start markers within a single page (e.g. p930 & p2034)
    line_markers = list(re.finditer(r"(?m)^([ \t]*)\(([٠-٩0-9]{1,2})\)", s))
    if len(line_markers) >= 2:
        nums = [int(m.group(2).translate(ARABIC_CHAR_MAP)) for m in line_markers]
        needs_fix = False
        fixed_nums = list(nums)
        # Case A: first marker is >=5 while second marker is 2 (p2034: [5, 2, 3] -> [1, 2, 3])
        if nums[0] >= 4 and nums[1] == 2:
            fixed_nums[0] = 1
            needs_fix = True
        # Case B: duplicate marker numbers on same page (p930: [1, 3, 3, 3] -> [1, 2, 3, 4])
        elif len(set(nums)) < len(nums) and nums[0] == 1:
            fixed_nums = list(range(1, len(nums) + 1))
            needs_fix = True
        if needs_fix:
            to_ar = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
            out_parts: list[str] = []
            last_end = 0
            for m, new_n in zip(line_markers, fixed_nums):
                out_parts.append(s[last_end : m.start()])
                out_parts.append(f"{m.group(1)}({str(new_n).translate(to_ar)})")
                last_end = m.end()
            out_parts.append(s[last_end:])
            s = "".join(out_parts)
    return s


def _separate_ahmad_remarks_lines(
    line_records: list[tuple[int, str]],
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Split a hadith's (page_idx, line) list into (body_lines, remark_lines).

    Strictly preserves Zawa'id Abdullah & al-Qati'i openers when at line 0 or after Tahwil '(ح)',
    and NEVER splits on Caliph 'قال أبو بكر:' or narrative 'قال أبي: فحدثت به...'.
    """
    if not line_records:
        return [], []

    for idx, (p_idx, ln) in enumerate(line_records):
        unvoc = strip_diacritics(ln).translate(ARABIC_CHAR_MAP).strip()

        if AHMAD_REMARK_LINE_UNVOC_RE.match(unvoc):
            if idx == 0:
                continue
            if ZAWAID_ISNAD_CONTINUATION_UNVOC_RE.match(unvoc):
                # Only treat as trailing remark if substantive Matn already preceded it!
                before_text = "\n".join(x[1] for x in line_records[:idx])
                if not PROPHET_ANCHOR_NORM_RE.search(normalize_ar(before_text)) and '"' not in before_text:
                    continue
            prev_unvoc = strip_diacritics(line_records[idx - 1][1]).translate(ARABIC_CHAR_MAP).strip()
            if re.search(r"(?:\(\s*ح\s*\)|[\s،\.]ح)\s*$", prev_unvoc):
                continue
            before_text = "\n".join(x[1] for x in line_records[:idx])
            if len(normalize_ar(before_text).split()) >= 3:
                return line_records[:idx], line_records[idx:]

        m_inl = AHMAD_REMARK_INLINE_UNVOC_RE.search(unvoc)
        if m_inl:
            rem_part = unvoc[m_inl.start(1) :]
            if ZAWAID_ISNAD_CONTINUATION_UNVOC_RE.match(rem_part):
                before_prefix = "\n".join(x[1] for x in line_records[:idx]) + " " + ln[: _map_clean_pos_to_orig(ln, m_inl.start(1))]
                if not PROPHET_ANCHOR_NORM_RE.search(normalize_ar(before_prefix)) and '"' not in before_prefix:
                    continue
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
            unvoc[:340],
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


def _strip_leading_taraddi(matn: str) -> str:
    """Strip any stray leading Taraddi ligature/phrase ('﵁، ') left at the head of a Matn."""
    m = re.sub(r"^[\uFD40-\uFD4F]+[\s،,:؛\-]*", "", matn)
    m = re.sub(r"^" + VOCALIZED_TARADDI_RE.pattern + r"[،,:؛\-]*\s*", "", m)
    return m.lstrip(" ،,:؛.-ـ")


def _extract_ahmad_sahabi_and_matn(
    block_text: str,
    *,
    prev_sahabi: str = "",
    same_chapter_as_prev: bool = False,
    musnad_sahabi: str = "",
) -> tuple[str, str, bool]:
    """Hybrid inline isnad stripper tuned specifically for Musnad Ahmad (98.7% single-line layout)."""
    text = block_text.strip()
    if not text:
        return "", "", False

    # Strip stray unbalanced leading quotation mark before an opening isnad ('" حَدَّثَنَا...' / '" قَالَ عَبْدُ اللهِ...')
    if text.startswith('"'):
        after_q = text[1:].lstrip()
        if ISNAD_ONLY_LINE_NORM_RE.match(normalize_ar(after_q[:90])):
            text = after_q

    # Step 0: Strip leading Zawa'id / Wijadah / Qati'i opening wrapper (preserving actual Matn)
    unvoc0 = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    m_lead = LEADING_ZAWAID_PREFIX_RE.match(unvoc0)
    if m_lead:
        cut0 = _map_clean_pos_to_orig(text, m_lead.end())
        rest0 = text[cut0:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(rest0).split()) >= 4:
            text = rest0

    # Step 0.5: Direct continuation starting with 'وقال: "..."' / 'وقال رسول الله ﷺ' / 'إن رسول الله ﷺ' / 'سمعت رسول الله'
    n0 = normalize_ar(text)
    if re.match(
        r"^(?:و?قال\s*:\s*\"|و?قالت\s*:\s*\"|و?قال\s+(?:رسول\s+الله|النبي)|"
        r"قال\s*:\s*و(?:قال\s+(?:رسول\s+الله|النبي)|كان\s+اخر|اتاه\s+ناس|سمعت\s+)|"
        r"و?قال\s*:\s*(?:جلس|كذا\s+قال\s+ابي)|ان\s+(?:رسول\s+الله|النبي)|"
        r"و?سمعت\s+(?:رسول\s+الله|النبي)|وذك[ر]?\s+انه)",
        n0,
    ):
        inh = prev_sahabi if same_chapter_as_prev and prev_sahabi else musnad_sahabi
        return inh, _strip_leading_taraddi(text), True

    # Step 1: Handle Tahwil ('ح') — slice after the LAST 'ح' before Prophet/Matn anchor
    unvoc_full = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    p_anchor = re.search(
        r"(?:ان|عن)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
        r"(?:قال|سمعت|رايت|كان|نهي|امر)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|[\uFDFA\uFD4C]",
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
            if not inh_sah:
                inh_sah = (prev_sahabi if same_chapter_as_prev and prev_sahabi else "") or musnad_sahabi
            return inh_sah, cand_z, True

    # Step 2: Newline-Before-Sahabi path (when line break separates isnad from Sahabi)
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

    # Step 3: Standard extractor on working text (handles Taraddi & classical isnad chains!)
    sah_raw, matn = extract_sahabi_and_matn(working)
    sah = _clean_sahabi(sah_raw)
    matn = _strip_leading_taraddi(matn)
    matn_norm = normalize_ar(matn)

    # Detect if Step 3 stopped early inside a chained isnad ('قال: حدثني...', 'قال عفان: حدثنا...')
    # OR clipped a narrative Matn opening ('أن امرأة رفعت...', 'أن رجلا أخذ...')
    early_cut = bool(EARLY_CUT_MATN_ISNAD_RE.match(matn_norm))
    clipped_narrative = bool(sah_raw and not sah)
    clipped_before_prophet = bool(
        not sah and re.match(r"^(?:رسول\s+الله|النبي)\b", matn_norm) and len(matn) < len(working) - 10
    )

    # Step 4: Musnad-tuned inline chain scan (handles 98.7% single-line Musnad Ahmad layout!)
    if (
        not sah
        or early_cut
        or clipped_narrative
        or clipped_before_prophet
        or ISNAD_LEAK_RE.search(matn_norm[:80])
    ) and ISNAD_ONLY_LINE_NORM_RE.match(normalize_ar(working[:90])):
        w_unvoc = strip_diacritics(working).translate(ARABIC_CHAR_MAP)

        # Step 4a: Explicit unnamed-Sahabi narrator ('رجل من أصحاب النبي ﷺ' / 'بعض أصحاب النبي ﷺ' / 'من رأى النبي ﷺ')
        # Preserves the exact scholarly description in sahabi_name without clipping 'النبي ﷺ' into the Matn!
        m_unnamed = re.search(
            r"(?:^|[\s،,:؛])(?:و?حدثتن[اي]|و?حدثن[اي]|و?اخبرتن[اي]|و?اخبرن[اي]|اخبره|حدثه|عن|سمع|سمعت)\s+"
            r"((?:رجل|رجال|شيخ|اعرابي|امراه|بعض)[،,\s]+(?:من\s+)?(?:اصحاب|ازواج|نساء)\s+(?:النبي|رسول\s+الله)(?:\s*[\uFDFA\uFD4C])?)"
            r"(?=\s*[،,:]?\s*(?:\bقال\b|\bقالت\b|\bان\b|\bانه\b|\bانها\b|\bيقول\b|\bتقول\b|\bسمعت\b|\bرايت\b|\bكان\b|\bكانت\b|\bعن\b))",
            w_unvoc[:420],
        )
        if m_unnamed:
            raw_desc = working[
                _map_clean_pos_to_orig(working, m_unnamed.start(1)) : _map_clean_pos_to_orig(
                    working, m_unnamed.end(1), include_diac=True
                )
            ]
            desc_clean = re.sub(r"\s*[،,]\s*", " ", raw_desc).strip(" ،,:؛.-ـ")
            cut_un = _map_clean_pos_to_orig(working, m_unnamed.end(1), include_diac=True)
            cand_matn_un = _strip_leading_taraddi(working[cut_un:].lstrip(" ،,:؛.-ـ\n"))
            cand_norm_un = normalize_ar(cand_matn_un)
            if (
                desc_clean
                and len(cand_norm_un.split()) >= 3
                and not ISNAD_LEAK_RE.search(cand_norm_un[:80])
                and not EARLY_CUT_MATN_ISNAD_RE.match(cand_norm_un)
            ):
                return desc_clean, cand_matn_un, False

        m_man_raa = re.search(
            r"(?:^|[\s،,:؛])(?:و?حدثن[اي]|و?اخبرن[اي]|عن)\s+(من)\s+(راي\s*:?\s*[\"«]?\s*(?:النبي|رسول\s+الله))",
            w_unvoc[:420],
        )
        if m_man_raa:
            cut_mr = _map_clean_pos_to_orig(working, m_man_raa.start(2))
            cand_matn_mr = _strip_leading_taraddi(working[cut_mr:].lstrip(" ،,:؛.-ـ\n"))
            if len(normalize_ar(cand_matn_mr).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(cand_matn_mr)[:80]):
                return "مَنْ رَأَى النَّبِيَّ ﷺ", cand_matn_mr, False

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
            else (m_quote.start() if m_quote and m_quote.start() < 480 else min(len(w_unvoc), 450))
        )
        m_matn_start = re.search(
            r"(?:قالت\s*:\s*دخلت|قال\s*:\s*(?:دخلت|خرجت|اتيت|قدمت|شهدت|رايت|كنت|كنا|بينما|قام\s+)|"
            r"ان\s+(?:رجلا|امراه|جاريه|اعرابيا|غلاما|ناسا|قوما)\s|"
            r"فسالناها|سئلت\s+عن|سئل\s+عن)",
            w_unvoc[:search_end],
        )
        if m_matn_start:
            search_end = m_matn_start.start() + (6 if not m_matn_start.group(0).startswith("ان ") else 0)

        prefix_win = w_unvoc[:search_end]
        narr_matches = list(
            re.finditer(
                r"(?:^|[\s،,:؛])(?:انه\s+سمع|انها\s+سمعت|سمع|عن|ان|سمعت|و?حدثتن[اي]|و?حدثن[اي]|و?اخبرتن[اي]|و?اخبرن[اي]|حدثها|اخبرته|اخبره|حدثه)\s+"
                r"((?:(?!\s(?:عن|حدثن[اي]|اخبرن[اي])\s)[^\n،:؛\"«﴿]){2,48}?)"
                r"(?=\s*(?:،|:|\bقال\b|\bقالت\b|\bقالا\b|\bيقول\b|\bتقول\b|\bان\b|\bانه\b|\bانها\b|"
                r"\bعن\b|\bسمع\b|\bسمعت\b|\bراي\b|\bرايت\b|\bسئل\b|\bسئلت\b|\bكان\b|\bكانت\b|\bرفعه\b|\bيرفعه\b|\bيحدث\b|$))",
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
            cand_matn = _strip_leading_taraddi(working[cut_at:].lstrip(" ،,:؛.-ـ\n"))
            cand_matn_norm = normalize_ar(cand_matn)
            if (
                len(cand_matn_norm.split()) >= 3
                and not ISNAD_LEAK_RE.search(cand_matn_norm[:80])
                and not EARLY_CUT_MATN_ISNAD_RE.match(cand_matn_norm)
            ):
                return cand_sah, cand_matn, False

        if m_prop:
            cut_unvoc = m_prop.start()
            m_verb = LEADING_PROPHET_ACTION_VERB_RE.search(w_unvoc[:cut_unvoc])
            if m_verb:
                cut_unvoc = m_verb.start(1)
            cut_at = _map_clean_pos_to_orig(working, cut_unvoc)
            cand_matn = _strip_leading_taraddi(working[cut_at:].strip())
            if len(normalize_ar(cand_matn).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(cand_matn)[:80]):
                return sah or musnad_sahabi, cand_matn, False

    # Guard imperative request 'حَدِّثْنَا عَنْ رَسُولِ اللهِ ﷺ وَاحْذَرْ، قَالَ: سَمِعْتُ...' (#18064, #18065)
    # where Step 3 stripped the speaker asking the Sahabi to narrate, leaving 'حدثنا...' at position 0.
    m_imp = re.match(
        r"^حدثنا\s+عن\s+(?:رسول\s+الله|النبي)[^\n:]{0,45}?(?=\bقال\s*:\s*سمعت)",
        strip_diacritics(matn).translate(ARABIC_CHAR_MAP),
    )
    if m_imp:
        cut_imp = _map_clean_pos_to_orig(matn, m_imp.end())
        cand_imp = matn[cut_imp:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(cand_imp).split()) >= 3:
            matn = cand_imp

    # Step 5: Dedicated Athar/Maqtu' chain-end fallback
    if ISNAD_LEAK_RE.search(normalize_ar(matn)[:80]) or EARLY_CUT_MATN_ISNAD_RE.match(normalize_ar(matn)):
        athar_res = _extract_athar_chain_end(working)
        if athar_res is not None:
            return athar_res[0] or musnad_sahabi, _strip_leading_taraddi(athar_res[1]), False

    # Step 6: Safe individual-Musnad fallback ONLY when sahabi_name is still empty (NEVER collective headings!)
    if not sah and musnad_sahabi:
        sah = musnad_sahabi

    return sah, _strip_leading_taraddi(matn), False


def _is_ref_only_stub(block_text: str) -> bool:
    """True for secondary isnad pointers ('بمثله / نحوه / بهذا الإسناد / فذكر الحديث') with NO Matn."""
    if block_text.count('"') >= 2 or "«" in block_text:
        return False
    norm_b = normalize_ar(block_text)
    words = norm_b.split()
    max_words = 70 if re.search(r"\bح\b", norm_b) else 45
    if len(words) > max_words:
        return False
    if ZIYADAH_IN_STUB_RE.search(norm_b):
        return False
    if REF_ONLY_END_RE.search(norm_b):
        return True
    return False


def _extract_ahmad_cross_ref_num(fn_text: str) -> int | None:
    """Musnad-Ahmad-tuned same-book cross-reference extractor (preserves parens; allows 'غير شيخ أحمد')."""
    if not fn_text:
        return None
    head = strip_diacritics(fn_text[:280]).translate(ARABIC_CHAR_MAP)
    head = re.sub(r"\s+", " ", head).strip()
    first_sent = re.split(r"(?:(?<!\.)\.(?!\.)|\n)", head)[0].strip()
    m = AHMAD_CROSS_REF_NUM_RE.search(first_sent)
    if not m:
        return extract_cross_ref_hadith_num(fn_text)
    # Reject ONLY if an external book name appears right before the matched number
    pre_ctx = first_sent[max(0, m.start() - 45) : m.end()]
    if AHMAD_EXTERNAL_BOOK_BEFORE_REF_RE.search(pre_ctx):
        return None
    try:
        num = int(m.group(1))
        return num if 1 <= num <= 27647 else None
    except ValueError:
        return None


def _strip_orphan_body_parens(text: str) -> str:
    """Strip any remaining orphaned editorial footnote markers '(١)'..'(٩)' outside ﴿...﴾."""
    if "(" not in text:
        return text
    q_spans = [(m.start(), m.end()) for m in QURAN_PLACEHOLDER_RE.finditer(text)]

    def _in_q(pos: int) -> bool:
        return any(s <= pos < e for s, e in q_spans)

    def _repl(m: re.Match[str]) -> str:
        if _in_q(m.start()):
            return m.group(0)
        n = int(m.group(2).translate(ARABIC_CHAR_MAP))
        # Allow normal footnote markers 1..9 and documented OCR typo '(٣٤)' (#22321)
        if not (1 <= n <= 9 or n == 34):
            return m.group(0)
        pre = normalize_ar(text[max(0, m.start() - 25) : m.start()])
        if re.search(r"(?:برقم|رقم|سوره|ايه|العدد|عدد|باب)\s*$", pre):
            return m.group(0)
        lead_sp, trail_sp = m.group(1), m.group(3)
        after_c = text[m.end() : m.end() + 1]
        before_c = text[m.start() - 1 : m.start()] if m.start() > 0 else ""
        if after_c and after_c in ".,،؛:!؟»\"])}\n":
            return ""
        if before_c and not before_c.isspace() and after_c and not after_c.isspace():
            return " " if (lead_sp or trail_sp) else ""
        return " " if (lead_sp and trail_sp) else (lead_sp or trail_sp)

    return re.sub(r"([ \t]*)\(([٠-٩0-9]{1,2})\)([ \t]*)", _repl, text)


def _classify_narration_type(
    *,
    matn_orig: str,
    sahabi_name: str,
    raw_block: str,
    verdict: ArnautVerdict,
    inherited_marfu: bool = False,
) -> NarrationType:
    """Classify Musnad Ahmad narration into marfu / qudsi / mawquf / maqtu / muallaq."""
    no_q = QURAN_PLACEHOLDER_RE.sub(" __QURAN__ ", matn_orig)
    expanded_matn = expand_islamic_ligatures(no_q)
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
    zawaid_tag: str = ""
    line_records: list[tuple[int, str]] = field(default_factory=list)
    extra_fn_refs: list[tuple[int, int]] = field(default_factory=list)


def _repair_monotonic_typos(blocks: list[_RawBlock]) -> int:
    """Repair documented Turath OCR digit typos monotonically across 1..27,647."""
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
    meta_by_page: dict[int, list[int]],
) -> int:
    """Resolve level for all 635 <span data-type='title'> tags missing data-level."""
    t_norm = normalize_ar(title_clean)
    if (page_idx, t_norm) in meta_page_levels:
        return meta_page_levels[(page_idx, t_norm)]
    if page_idx in meta_by_page and len(meta_by_page[page_idx]) == 1:
        return meta_by_page[page_idx][0]
    if re.match(r"^(?:مسند\s+(?:العشره|الصحابه|اهل\s+البيت|المكثرين|المكيين|المدنيين|الشاميين|الكوفيين|البصريين|الانصار|النساء|القبائل)|ومن\s+مسند\s+بني|تتمه\s+مسند\s+الانصار|احاديث\s+رجال|الملحق)", t_norm):
        return 1
    return 2


@register_parser
class AhmadParser(BaseBookParser):
    """Isolated Stage A parser for Musnad Ahmad (25794 — Mu'assasat al-Risalah / Shu'ayb al-Arna'ut)."""

    book_id = 25794

    @property
    def expected_hadith_count(self) -> int | None:
        return super().expected_hadith_count or 27647

    def parse(self) -> list[RawExtractedItem]:
        # Build (page_idx, norm_title) -> level lookup from meta.indexes.headings (resolves 635/635 no-level spans!)
        meta_page_levels: dict[tuple[int, str], int] = {}
        meta_by_page: dict[int, list[int]] = {}
        for h in self.indexes.get("headings", []):
            p_h = h.get("page")
            if p_h is None:
                continue
            p_int = int(p_h)
            lvl_int = int(h.get("level") or 2)
            t_h = normalize_ar(clean_raw_markup(str(h.get("title") or ""), preserve_newlines=False))
            if t_h:
                meta_page_levels[(p_int, t_h)] = lvl_int
            meta_by_page.setdefault(p_int, []).append(lvl_int)

        # Pass 1: Filter 253 non-content pages across all 45 vols, preprocess & stitch 43,953 footnotes!
        page_records: list[tuple[int, str | None, int | None, str, str]] = []
        fn_stream: list[tuple[int, str]] = []

        for idx1, vol, page_num, raw_text, default_chapter in self.iter_author_pages(
            skip_non_author=False
        ):
            body, fn_raw = split_risalah_page(raw_text)
            if _is_ahmad_non_content_page(idx1, vol, page_num, body):
                continue
            page_records.append((idx1, vol, page_num, body, default_chapter))
            fn_stream.append((idx1, _preprocess_ahmad_footnote(fn_raw)))

        fn_map = stitch_risalah_footnotes(fn_stream, marker_style="paren")

        # Pass 2: Segment body stream into numbered hadith blocks (100.00% of 1..27,647!)
        blocks: list[_RawBlock] = []
        current: _RawBlock | None = None
        heading_stack: list[tuple[int, str]] = []
        title_fn_keys: set[tuple[int, int]] = set()

        def current_chapter_str(fallback: str) -> str:
            return " > ".join(t for _, t in heading_stack) if heading_stack else fallback

        for idx1, vol, page_num, body, default_chapter in page_records:
            if not body:
                continue

            # Strip end-of-Musnad colophons cleanly
            b = END_OF_MUSNAD_LINE_RE.sub("", body)
            b = END_OF_MUSNAD_INLINE_RE.sub("", b)
            b = LEADING_DIGIT_DIAC_RE.sub(r"\1\2", b)
            b = INNER_DIGIT_DIAC_RE.sub(r"\1\2", b)

            # Turn inline <span data-type="title"> (+ trailing '(N)') into sentinel lines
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
                lvl = (
                    int(lm.group(1))
                    if lm
                    else _infer_title_level(idx1, title_clean, meta_page_levels, meta_by_page)
                )
                return f"\n@@TITLE:{lvl}:{title_clean}@@\n"

            b = TITLE_SPAN_FULL_RE.sub(_span_to_sentinel, b)
            b = INLINE_HADITH_SPLIT_RE.sub(r"\1\n\2", b)
            b = INLINE_AFTER_QALA_COLON_RE.sub(r"\1\n\2", b)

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

                # Skip non-hadith standalone banner lines between headings and hadiths
                # (e.g. 'تتمة مسند أبي هريرة ﵁' on p6642, 'هذه الأحاديث زيادات عبد الله...' on p22098)
                ls_norm = normalize_ar(ls)
                if current is None or (li == 0 and STANDALONE_MUSNAD_BANNER_RE.match(ls_norm) and len(ls_norm.split()) <= 16):
                    if STANDALONE_MUSNAD_BANNER_RE.match(ls_norm) and not re.match(r"^[٠-٩0-9•°\*]", ls):
                        for k in extract_page_markers_from_text(ls, idx1, fn_map, marker_style="paren"):
                            title_fn_keys.add(k)
                        continue
                if idx1 == 22098 and ls_norm.startswith("هذه الاحاديث زيادات عبد الله"):
                    for k in extract_page_markers_from_text(ls, idx1, fn_map, marker_style="paren"):
                        title_fn_keys.add(k)
                    continue

                new_num: int | None = None
                new_sub: str | None = None
                new_zawaid: str = ""
                rest_text: str = ""
                extra_refs: list[tuple[int, int]] = []

                # Recover the 3 documented unnumbered hadiths (#5632 p4330, #9126 p7252, #18028 p14512)
                if (
                    current is not None
                    and current.raw_num in {5631, 9125, 18027}
                    and (
                        (idx1 == 4330 and ls_norm.startswith("حدثنا يحيي بن ادم"))
                        or (idx1 == 7252 and ls_norm.startswith("وقال ابو هريره"))
                        or (idx1 == 14512 and ls_norm.startswith("حدثنا عبد الرحمن بن مهدي"))
                    )
                ):
                    new_num = current.raw_num + 1
                    rest_text = ls
                else:
                    ls_clean = STRAY_LEAD_BEFORE_NUM_RE.sub("", ls)
                    # Capture any stray footnote marker right before number (e.g. p13959 '(١) ١٧٤٦١ -')
                    if ls_clean != ls and ls.startswith("("):
                        pre_part = ls[: len(ls) - len(ls_clean)]
                        if current is not None:
                            for k in extract_page_markers_from_text(pre_part, idx1, fn_map, marker_style="paren"):
                                current.extra_fn_refs.append(k)

                    m_comp = COMPOUND_NUM_LINE_RE.match(ls_clean)
                    if m_comp:
                        n1 = int(m_comp.group(1).translate(ARABIC_CHAR_MAP))
                        n2 = int(m_comp.group(2).translate(ARABIC_CHAR_MAP))
                        new_num = n1
                        new_sub = f"-{n2}"
                        rest_text = m_comp.group(3).strip()
                    else:
                        m_sym = SYM_NUM_LINE_RE.match(ls_clean)
                        if m_sym:
                            sym = re.sub(r"\s+", "", m_sym.group(1))
                            new_num = int(m_sym.group(2).translate(ARABIC_CHAR_MAP))
                            if m_sym.group(3):
                                new_sub = f"/{m_sym.group(3).translate(ARABIC_CHAR_MAP)}"
                            elif m_sym.group(4):
                                new_sub = " (م)"
                            if m_sym.group(5):
                                extra_refs = extract_page_markers_from_text(
                                    m_sym.group(5), idx1, fn_map, marker_style="paren"
                                )
                            if "•" in sym:
                                new_zawaid = "زوائد عبد الله"
                            elif "°" in sym:
                                new_zawaid = "وجادة عبد الله"
                            elif "*" in sym:
                                new_zawaid = "رواية عبد الله عن أبيه وغيره"
                            rest_text = m_sym.group(6).strip()
                        else:
                            m_sl = SLASH_NUM_LINE_RE.match(ls_clean)
                            if m_sl:
                                new_num = int(m_sl.group(1).translate(ARABIC_CHAR_MAP))
                                new_sub = f"/{m_sl.group(2).translate(ARABIC_CHAR_MAP)}"
                                rest_text = m_sl.group(3).strip()
                            else:
                                m_mg = MARGINAL_M_LINE_RE.match(ls_clean)
                                if m_mg:
                                    new_num = int(m_mg.group(1).translate(ARABIC_CHAR_MAP))
                                    new_sub = " (م)"
                                    rest_text = m_mg.group(3).strip()
                                else:
                                    m_da = DASH_NUM_LINE_RE.match(ls_clean)
                                    if m_da:
                                        cand_rest = m_da.group(2).strip()
                                        if not CHAPTER_TITLE_NORM_RE.match(normalize_ar(cand_rest)):
                                            new_num = int(m_da.group(1).translate(ARABIC_CHAR_MAP))
                                            rest_text = cand_rest
                                    else:
                                        m_nd = NODASH_NUM_LINE_RE.match(ls_clean)
                                        if m_nd:
                                            cand_rest = m_nd.group(2).strip()
                                            if ISNAD_STARTER_NORM_RE.match(normalize_ar(cand_rest)):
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
                        zawaid_tag=new_zawaid,
                        extra_fn_refs=extra_refs,
                    )
                    blocks.append(current)
                    if rest_text:
                        current.line_records.append((idx1, rest_text))
                elif current is not None:
                    current.end_page_idx = idx1
                    current.line_records.append((idx1, ls))

        # Pass 3: Monotonic typo repair on printed/OCR hadith numbers (8 documented typos)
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
                list[tuple[int, int]],
            ]
        ] = []
        claimed_fn_keys: set[tuple[int, int]] = set(title_fn_keys)

        for blk in blocks:
            body_lns, remark_lns = _separate_ahmad_remarks_lines(blk.line_records)
            body_refs: list[tuple[int, int]] = []
            remark_refs: list[tuple[int, int]] = []
            line_marker_nums: dict[int, set[int]] = {}
            unmatched_markers: list[tuple[int, int]] = []

            for k in blk.extra_fn_refs:
                if k in fn_map and k not in body_refs:
                    body_refs.append(k)
                    claimed_fn_keys.add(k)

            for p_idx, ln in body_lns:
                refs = extract_page_markers_from_text(ln, p_idx, fn_map, marker_style="paren")
                if refs:
                    line_marker_nums.setdefault(p_idx, set()).update(r[1] for r in refs)
                for r in refs:
                    if r not in body_refs:
                        body_refs.append(r)
                        claimed_fn_keys.add(r)
                # Track unmatched body markers outside ﴿...﴾ for safe next-page spillover recovery (e.g. p1827)
                ln_no_q = QURAN_PLACEHOLDER_RE.sub(" ", ln)
                for m_raw in re.finditer(r"\(([٠-٩0-9]{1,2})\)", ln_no_q):
                    mn = int(m_raw.group(1).translate(ARABIC_CHAR_MAP))
                    if (p_idx, mn) not in fn_map:
                        unmatched_markers.append((p_idx, mn))

            for p_idx, ln in remark_lns:
                refs = extract_page_markers_from_text(ln, p_idx, fn_map, marker_style="paren")
                if refs:
                    line_marker_nums.setdefault(p_idx, set()).update(r[1] for r in refs)
                for r in refs:
                    if r not in remark_refs:
                        remark_refs.append(r)
                        claimed_fn_keys.add(r)

            split_blocks.append(
                (blk, body_lns, remark_lns, body_refs, remark_refs, line_marker_nums, unmatched_markers)
            )

        # Recover same-page OCR-shifted footnotes (e.g. p1827 body 1,2,3 -> fn 4,5,6; p1624 body 2 -> fn 7),
        # spillover footnotes on p_idx+1, and unclaimed orphan (p, 1) footnotes!
        unmatched_by_page: dict[int, list[tuple[int, int]]] = {}
        for sb_idx, (_, _, _, _, _, _, unmatched_markers) in enumerate(split_blocks):
            for p_idx, mn in unmatched_markers:
                entry = (sb_idx, mn)
                if entry not in unmatched_by_page.get(p_idx, []):
                    unmatched_by_page.setdefault(p_idx, []).append(entry)

        unclaimed_by_page: dict[int, list[tuple[int, int]]] = {}
        for k in fn_map:
            if k not in claimed_fn_keys:
                unclaimed_by_page.setdefault(k[0], []).append(k)
        for p_idx in unclaimed_by_page:
            unclaimed_by_page[p_idx].sort(key=lambda x: x[1])

        # 1) Same-page bijective / positional matching for OCR-shifted markers on page p
        for p_idx, u_list in unmatched_by_page.items():
            avail = [k for k in unclaimed_by_page.get(p_idx, []) if k not in claimed_fn_keys]
            if not avail:
                continue
            if len(u_list) == len(avail) or (len(u_list) <= len(avail) and len(u_list) <= 3):
                for (sb_idx, mn), fn_k in zip(u_list, avail):
                    _, _, _, body_refs, _, line_marker_nums, _ = split_blocks[sb_idx]
                    if fn_k not in body_refs:
                        body_refs.append(fn_k)
                    claimed_fn_keys.add(fn_k)
                    line_marker_nums.setdefault(p_idx, set()).add(mn)

        # 2) Next-page spillover (p_idx + 1) and unclaimed single orphan (p, 1)
        for blk, body_lns, remark_lns, body_refs, remark_refs, line_marker_nums, unmatched_markers in split_blocks:
            for p_idx, mn in unmatched_markers:
                if mn in line_marker_nums.get(p_idx, set()):
                    continue
                spill_key = (p_idx + 1, mn)
                if spill_key in fn_map and spill_key not in claimed_fn_keys:
                    body_refs.append(spill_key)
                    claimed_fn_keys.add(spill_key)
                    line_marker_nums.setdefault(p_idx, set()).add(mn)
            if not body_refs:
                body_end_p = body_lns[-1][0] if body_lns else blk.end_page_idx
                for p_cand in (body_end_p, blk.start_page_idx):
                    key1 = (p_cand, 1)
                    if key1 in fn_map and key1 not in claimed_fn_keys:
                        body_refs.append(key1)
                        claimed_fn_keys.add(key1)
                        break

        # Pass 4A: Primary Shu'ayb al-Arna'ut grading (deferring explicit numbered cross-refs for Pass 4B!)
        prepared: list[
            tuple[_RawBlock, str, str, list[tuple[int, int]], list[tuple[int, int]]]
        ] = []
        verdicts: list[ArnautVerdict] = []
        verdict_by_num: dict[int, ArnautVerdict] = {}
        last_verdict: ArnautVerdict | None = None

        for blk, body_lns, remark_lns, body_refs, remark_refs, line_marker_nums, _ in split_blocks:
            clean_body_lines = [
                _strip_orphan_body_parens(
                    strip_body_footnote_markers(ln, paren_marker_nums=line_marker_nums.get(p_idx))
                )
                for p_idx, ln in body_lns
            ]
            clean_remark_lines = [
                _strip_orphan_body_parens(
                    strip_body_footnote_markers(ln, paren_marker_nums=line_marker_nums.get(p_idx))
                )
                for p_idx, ln in remark_lns
            ]
            hadith_body = "\n".join(ln for ln in clean_body_lines if ln.strip()).strip()
            compiler_remark = "\n".join(ln for ln in clean_remark_lines if ln.strip()).strip()

            body_fn_texts = [fn_map[k] for k in body_refs if k in fn_map]
            verdict = classify_arnaut_verdict(
                body_fn_texts,
                compiler_name="أحمد",
                compiler_remark=compiler_remark,
                prev_verdict=last_verdict,
                defer_numbered_cross_ref=True,
            )
            if verdict.grade_tier == "unknown" and remark_refs:
                rem_fn_texts = [fn_map[k] for k in remark_refs if k in fn_map]
                rem_verdict = classify_arnaut_verdict(
                    rem_fn_texts,
                    compiler_name="أحمد",
                    compiler_remark=compiler_remark,
                    prev_verdict=last_verdict,
                    defer_numbered_cross_ref=True,
                )
                if rem_verdict.grade_tier != "unknown":
                    verdict = rem_verdict

            prepared.append((blk, hadith_body, compiler_remark, body_refs, remark_refs))
            verdicts.append(verdict)
            if verdict.grade_tier != "unknown":
                last_verdict = verdict
                if blk.sub_num is None or blk.sub_num.startswith("-"):
                    verdict_by_num[blk.raw_num] = verdict

        # Pass 4B: Two-pass numbered cross-reference resolution ('تقدم برقم N', 'سيأتي برقم N', 'هو مكرر (N)', 'انظر (N)')
        # Runs up to 3 hops to resolve chained cross-references cleanly!
        for _hop in range(3):
            resolved_any = False
            for idx, (blk, _hb, _cr, body_refs, remark_refs) in enumerate(prepared):
                v = verdicts[idx]
                if v.grade_tier != "unknown":
                    continue
                cand_texts = [fn_map[k] for k in (body_refs + remark_refs[:1]) if k in fn_map]
                for ft in cand_texts:
                    ref_num = _extract_ahmad_cross_ref_num(ft)
                    if ref_num is not None and ref_num in verdict_by_num:
                        tv = verdict_by_num[ref_num]
                        verdicts[idx] = ArnautVerdict(
                            grade_tier=tv.grade_tier,
                            grade_authenticated_by=tv.grade_authenticated_by,
                            grade_weakened_list=list(tv.grade_weakened_list),
                            grade_note_ar=v.grade_note_ar or f"إحالة إلى #{ref_num}: {tv.grade_note_ar[:160]}",
                            drop_reason=tv.drop_reason,
                            is_mawquf_hint=v.is_mawquf_hint or tv.is_mawquf_hint,
                            is_maqtu_hint=v.is_maqtu_hint or tv.is_maqtu_hint,
                            is_mursal_hint=v.is_mursal_hint or tv.is_mursal_hint,
                            needs_prev_inherit=True,
                            verdict_footnote_raw=ft[:400],
                        )
                        if blk.sub_num is None or blk.sub_num.startswith("-"):
                            verdict_by_num[blk.raw_num] = verdicts[idx]
                        resolved_any = True
                        break
            if not resolved_any:
                break

        # Final fallback for deferred prev-inherit items (or 'مكرر الذي قبله' / 'في الذي قبله')
        for idx, (blk, _hb, _cr, body_refs, _rr) in enumerate(prepared):
            if verdicts[idx].grade_tier == "unknown" and idx > 0:
                should_inherit = verdicts[idx].needs_prev_inherit
                if not should_inherit and body_refs:
                    fn_head = normalize_ar(" ".join(fn_map.get(k, "")[:180] for k in body_refs))
                    if AHMAD_PREV_REF_RE.search(fn_head):
                        should_inherit = True
                if should_inherit:
                    pv = verdicts[idx - 1]
                    if pv.grade_tier != "unknown":
                        verdicts[idx] = ArnautVerdict(
                            grade_tier=pv.grade_tier,
                            grade_authenticated_by=pv.grade_authenticated_by,
                            grade_weakened_list=list(pv.grade_weakened_list),
                            grade_note_ar=verdicts[idx].grade_note_ar or pv.grade_note_ar,
                            drop_reason=pv.drop_reason,
                            is_mawquf_hint=verdicts[idx].is_mawquf_hint or pv.is_mawquf_hint,
                            is_maqtu_hint=verdicts[idx].is_maqtu_hint or pv.is_maqtu_hint,
                            is_mursal_hint=verdicts[idx].is_mursal_hint or pv.is_mursal_hint,
                            needs_prev_inherit=True,
                            verdict_footnote_raw=verdicts[idx].verdict_footnote_raw,
                        )

        # Pass 5: Build clean RawExtractedItems with inline isnad stripping, Musnad fallback & stub folding
        items: list[RawExtractedItem] = []
        last_accepted_item: RawExtractedItem | None = None
        last_item_any: RawExtractedItem | None = None
        musnad_sahabi_cache: dict[str, str] = {}

        for idx, (blk, hadith_body, compiler_remark, _br, _rr) in enumerate(prepared):
            verdict = verdicts[idx]
            hadith_num_str = f"{blk.raw_num}{blk.sub_num}" if blk.sub_num else str(blk.raw_num)

            # Fold Risalah printed-edition deleted-duplicate dot-placeholder slots (12 slots like #2331, #4202, #7047)
            # into preceding item's internal_takhrij so 100.00% of 1..27,647 remain accounted for with empty_matns=0!
            if not normalize_ar(hadith_body).strip():
                target_item = last_accepted_item or last_item_any
                if target_item is not None:
                    target_item.internal_takhrij.append(
                        {
                            "hadith_num": hadith_num_str,
                            "vol": blk.vol,
                            "page_num": blk.page_num,
                            "chapter_ar": blk.chapter_ar,
                            "reason": "printed_duplicate_placeholder",
                        }
                    )
                continue

            # Fold pure secondary-chain pointers ('بمثله / نحوه / بهذا الإسناد / فذكر الحديث') into preceding accepted hadith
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
                continue

            if blk.chapter_ar not in musnad_sahabi_cache:
                musnad_sahabi_cache[blk.chapter_ar] = _extract_individual_sahabi_from_chapter(blk.chapter_ar)
            musnad_sahabi = musnad_sahabi_cache[blk.chapter_ar]

            same_ch_prev = bool(last_item_any and last_item_any.chapter_ar == blk.chapter_ar)
            prev_sah = last_item_any.sahabi_name if last_item_any else ""
            prev_was_marfu = bool(
                last_item_any and last_item_any.narration_type in {"marfu", "qudsi"}
            )

            sahabi_name, matn_original, inherited_chain = _extract_ahmad_sahabi_and_matn(
                hadith_body,
                prev_sahabi=prev_sah,
                same_chapter_as_prev=same_ch_prev,
                musnad_sahabi=musnad_sahabi,
            )

            narration_type = _classify_narration_type(
                matn_orig=matn_original,
                sahabi_name=sahabi_name,
                raw_block=hadith_body,
                verdict=verdict,
                inherited_marfu=(inherited_chain and same_ch_prev and prev_was_marfu),
            )

            grade_note = verdict.grade_note_ar
            if blk.zawaid_tag:
                grade_note = f"[{blk.zawaid_tag}] {grade_note}".strip()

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
                grade_note_ar=grade_note,
                narration_type=narration_type,
                drop_reason=verdict.drop_reason,
                raw_footnote=verdict.verdict_footnote_raw,
            )
            items.append(item)
            last_item_any = item
            if item.grade_tier != "daif_consensus":
                last_accepted_item = item

        return items


if __name__ == "__main__":
    from scripts.pipeline.book_gate_runner import run_book_gate

    passed, _ = run_book_gate(25794)
    raise SystemExit(0 if passed else 2)
