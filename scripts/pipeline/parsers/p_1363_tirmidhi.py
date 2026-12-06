"""Isolated Stage A parser for Jami' al-Tirmidhi (turath_id=1363, rank 04).

Edition: Dar al-Risalah al-Alamiyyah (edited by Shu'ayb al-Arna'ut & 6 co-editors, 2009).
Relies on p_risalah_base.py for Wave-2 footnote splitting, multi-page stitching, and Arna'ut grading.

Key empirical adaptations documented in 04_1363_tirmidhi_structure_report.md:
  - Skips 195 intro/non_author pages (vol='مقدمة'); vols 1..6 have zero cover pages and 21 dot-filler pages.
  - 100% clean numbering across 1..4300 (4,303 blocks = 4,300 standard + 54/1 + 4080 م + 4093 م) and
    100.00% body (^N) -> footnote (^N) match (6,209/6,209).
  - Rejoins cross-page mid-sentence wrapped lines before separating Hadith Matn from Imam al-Tirmidhi's
    commentary (Dar al-Risalah omits 'قال أبو عيسى:' and starts commentary directly on new lines:
    'هذا حديث ...', 'حديث <صحابي> ...', 'وفي الباب عن ...', 'والعمل على هذا ...', 'وقد روي ...', etc.).
  - Separates Imam al-Tirmidhi's commentary BEFORE Arna'ut footnote attribution so footnotes attached
    to secondary narrations quoted inside Tirmidhi's commentary never overwrite the main hadith's grade.
  - Implements two-pass numbered cross-ref resolution ('سلف تخريجه برقم N' / 'يأتي تخريجه برقم N') AND
    the Scholarly Dual-Grading Matrix (Imam al-Tirmidhi inline verdict x Shu'ayb al-Arna'ut footnote):
      * Whenever Imam al-Tirmidhi authenticates/improves ('صحيح' / 'حسن صحيح' / 'حسن' / 'حسن غريب')
        while Shu'ayb al-Arna'ut weakens -> strictly preserved as 'mukhtalaf' (NEVER dropped!).
      * Only when Arna'ut weakens AND Tirmidhi says 'غريب' alone / weakens / gives no auth (and no other
        scholar authenticates) -> quarantined as 'daif_consensus'.
  - Exploits Dar al-Risalah's Newline-Before-Sahabi (79.5%) + Tahwil ('ح') + 'وبهذا الإسناد' inheritance
    + ref-only stub folding into internal_takhrij.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Literal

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
    _score_verdict_candidate,
    classify_arnaut_verdict,
    extract_cross_ref_hadith_num,
    extract_page_markers_from_text,
    split_risalah_page,
    stitch_risalah_footnotes,
    strip_body_footnote_markers,
)

TirmidhiInlineTier = Literal["sahih", "hasan", "gharib_only", "weak", "none"]

TITLE_SPAN_FULL_RE = re.compile(
    r'<span\s+data-type="title"([^>]*)>(.*?)</span>(\s*\(\^[٠-٩0-9]{1,2}\)\s*\.?)?',
    re.DOTALL | re.IGNORECASE,
)
DATA_LEVEL_RE = re.compile(r'data-level="(\d+)"', re.IGNORECASE)

# Line-level hadith header matchers (100% clean in 1363.json: 4,300 dash + 1 slash + 2 marginal م)
SLASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*/\s*([٠-٩0-9]{1,2})\s*[-–—]\s*(.*)$")
MARGINAL_M_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*(?:م|\(م\))\s*[-–—]\s*(.*)$")
DASH_NUM_LINE_RE = re.compile(r"^\s*([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$")
CHAPTER_TITLE_NORM_RE = re.compile(r"^(?:باب\b|ابواب\b|كتاب\b|مقدمه\b|فصل\b)")
STANDALONE_HEADER_NOISE_RE = re.compile(r"^(?:﷽|عن رسول الله\s*[-–—\s]*ﷺ[-–—\s]*)$")

# Cross-page sentence-end check (ignoring trailing footnote markers '(^1)' and quotes)
SENTENCE_END_RE = re.compile(r"[\.\!\؟»\"'\)]\s*(?:\(\^[٠-٩0-9]{1,2}\)\s*)*[\.\!\؟»\"']?\s*$")

# Imam al-Tirmidhi's commentary line openers (on diacritic-stripped, Arabic-mapped text)
# Carefully excludes narrator Ziyadat ('قال أبو معاوية في حديثه: "..."') and Tahwil isnads ('قال سفيان: وحدثنا...')
TIRMIDHI_COMMENT_START_UNVOC_RE = re.compile(
    r"^\[?\s*(?:و\s*)?(?:"
    r"قال\s+ابو\s+عيسي\b|قال\s+محمود\s*:\s*هذا\s+حديث\b|"
    r"هذا\s+(?:حديث|الحديث|اسناد|اصح|هو\s+اصح|اشبه|احسن|قول|غريب|حسن|صحيح|ضعيف|منكر|مرسل|موقوف|مقطوع|مضطرب)\b|"
    r"حديث\s+(?:حسن|صحيح|غريب|ضعيف|منكر|ليس|لا\s+يصح|لا\s+نعرفه|لا\s+يروي|مضطرب|مرسل|موقوف|منقطع)\b|"
    r"حديث\s+[^\.\n]{2,50}?(?:\bحديث\b|اصح\s+شيء|احسن\s+شيء|اصح\s+من|احسن\s+من|لا\s+يروي|لا\s+نعرفه|ليس\s+(?:هو|بصحيح|بالقوي|بذاك|اسناده)|رواه\s+|انما\s+|في\s+اسناده|قد\s+روي)|"
    r"في\s+الباب\b|"
    r"العمل\s+علي\s+هذا|العمل\s+عليه\b|"
    r"قد\s+روي\b|قد\s+روى\b|يروي\s+هذا\s+الحديث|روي\s+(?:عن\s+(?:النبي|ابن|ابي|عائشه|انس|جابر|علي|عمر|عثمان|معاذ|سالم|الزهري|قتاده|شعبه|سفيان|مالك|عمرو)|هذا\s+الحديث|عنه\s*:|بعضهم|شعبه|سفيان|مالك|حماد|غير\s+واحد|من\s+غير\s+وجه|ايضا|عبد\s+الله\s+بن\s+المبارك|وكيع|هشيم|عبيد\s+الله|ابن\s+جريج|اسرائيل|معمر|الاوزاعي|الاعمش|ابو\s+اسحاق|مسعر|يحيي\s+بن|اسماعيل|يزيد\s+بن|خالد|جرير|الزهري|قتاده)|"
    r"رواه\s+(?:غير\s+واحد|عبيد\s+الله|ابن|مالك|شعبه|سفيان|هشيم|وكيع|الثوري|احمد|البخاري|مسلم|ابو|عبد|محمد|سعيد|عمرو|يحيي|اسماعيل|جرير|حماد|خالد|الاعمش|الزهري|قتاده)|"
    r"هكذا\s+روي|هكذا\s+رواه|انما\s+روي|انما\s+رواه|انما\s+رفع\s+هذا\s+الحديث|هكذا\s+قال|"
    r"كلا\s+الحديثين\s+|روايه\s+[^\.\n]{2,25}\s+اصح\b|"
    r"معني\s+(?:هذا|قوله|الحديث)|تفسير\s+(?:هذا|قوله|الحديث)|فقه\s+هذا\s+الحديث|"
    r"سالت\s+محمدا|سمعت\s+محمدا|سمعت\s+محمد\s+بن\s+اسماعيل|قال\s+محمد\s+بن\s+اسماعيل|قال\s+محمد\s*:|قال\s+البخاري\b|"
    r"سمعت\s+ابا\s+زرعه|قال\s+ابو\s+زرعه|سمعت\s+الجارود|سمعت\s+اسحاق|سمعت\s+عبد\s+الله\s+بن\s+عبد\s+الرحمن|"
    r"سمعت\s+احمد\s+بن\s+الحسن|سمعت\s+قتيبه|سمعت\s+هنادا|سمعت\s+علي\s+بن\s+المديني|سمعت\s+يحيي\s+بن|"
    r"الصحيح\s+(?:عن|ان|هو|عند|في)|المعروف\s+(?:عن|عند|ان)|لا\s+نعرفه\b|لا\s+نعرف\s+هذا\s+الحديث|ليس\s+اسناده\b|ليس\s+باسناده\b|"
    r"بهذا\s+يقول|قال\s+(?:الشافعي|احمد|اسحاق|مالك|سفيان|بعض\s+اهل\s+العلم|اهل\s+العلم|اكثر\s+اهل\s+العلم|غير\s+واحد\s+من\s+اهل\s+العلم|سفيان\s+الثوري|ابن\s+المبارك|الاوزاعي|ابو\s+حنيفه|ابراهيم\s+النخعي)(?!\s*:?\s*و?(?:حدثن|اخبرن|انبان|سمعت))\b|"
    r"هو\s+قول\s+(?:اكثر|بعض|اهل|الشافعي|احمد|اسحاق|مالك|سفيان|ابن|ابي|عطاء|النخعي|العلماء)|"
    r"اختلف\s+اهل\s+العلم|رخص\s+(?:قوم|بعض)\s+من\s+اهل\s+العلم|كره\s+(?:قوم|بعض)\s+من\s+اهل\s+العلم|"
    r"قد\s+(?:رخص|كره|ذهب|اختلف|تكلم|ضعف|اسند|ارسله|تابعه|وهم|تفرد|اخطا|روي\s+عن)|"
    r"اسناده\s+(?:ليس|ضعيف|حسن|صحيح|مضطرب|مجهول|منقطع)|في\s+اسناده\b|"
    r"ذكر\s+محمد\s+بن\s+بشار\s+في\s+هذا\s+الحديث|"
    r"(?:ابو|ابن|عبد|محمد|احمد|سعيد|عمرو|يحيي|عمر|علي|سليمان|خالد|سعد|يزيد|ابراهيم|اسماعيل|جعفر|الحسن|الوليد|حماد|شعبه|سفيان|مالك|قتاده|حنش|سماك|شريك|هشيم|عطيه|جابر|العلاء)\s+[^\n]{0,35}\s*:?\s*(?:اسمه\s*:?|يكني\s+|يقال\s+له\s*:?|هذا\s+هو|هو\s+ابن\s+|قد\s+سمع\s+من|لم\s+يسمع\s+من|لم\s+يدرك\s+|ثقه\b|ضعيف\s+عند|صدوق\b|ليس\s+بالقوي|كوفي\b|بصري\b|شامي\b|مدني\b|مصري\b|مكي\b|حمصي\b|مجهول\b|صاحب\s+النبي)"
    r")"
)

# Secondary post-verdict-footnote commentary openers (only trigger AFTER a grading footnote has ended the Matn!)
POST_VERDICT_TIRMIDHI_RE = re.compile(
    r"^(?:و\s*)?(?:اخبرنا\s+بذلك|حدثنا\s+بذلك|انبانا\s+بذلك|قال\s+محمد\s+بن\s+اسحاق\s*:|"
    r"قال\s+ابو\s+بكر\s+بن\s+عياش|قال\s+سفيان|قال\s+وكيع|قال\s+ابن\s+المبارك|"
    r"قال\s+عبد\s+الرحمن\s+بن\s+مهدي|قال\s+يحيي\s+بن\s+سعيد|قال\s+علي\s+بن\s+المديني|"
    r"قال\s+قتيبه\s*:\s*(?:معناه|يقول)|قال\s+اسحاق\s*:|قال\s+الشافعي|قال\s+احمد\s*:|"
    r"قد\s+قال\s+|يريد\s+بقوله|يعني\s+بقوله|انما\s+قال|انما\s+عني|يقال\s+:|"
    r"من\s+كرهه\s+انما|من\s+رخص\s+|في\s+هذا\s+الباب|كل\s+هذا\s+|"
    r"لا\s+اعلم|لا\s+نعلم\s+احدا|سمعت\s+[^\s]{2,20}\s+يقول\s*:|"
    r"حدثنا\s+الأنصاري|حدثنا\s+الانصاري|"
    r"[^\s:]{2,18}\s*:\s*[^\.\n]{2,35}\.\s*$)"
)

# Inline Tirmidhi verdict appended on the same line after '(^N).' or quote-period
INLINE_TIRMIDHI_VERDICT_UNVOC_RE = re.compile(
    r"(?:\(\^[٠-٩0-9]{1,2}\)\s*\.?|\.\s*|\"\.\s*)\s+"
    r"((?:و\s*)?(?:قال\s+ابو\s+عيسي\s*:\s*)?(?:هذا\s+حديث\s+(?:حسن|صحيح|غريب|ضعيف|منكر|لا\s+يصح|ليس)|"
    r"وفي\s+الباب\s+عن\b|وكأن\s+هذا\s+اصح|وكان\s+هذا\s+اصح|وهذا\s+اصح\s+من|هكذا\s+روي\s+))"
)

# Leading compiler / shaykh isnad wrappers (e.g. '#10 وقد روى هذا الحديث ابن لهيعة...', '#277 قال عبد الله: وقال المعلى: حدثنا...')
LEADING_SHAYKH_ISNAD_PREFIX_RE = re.compile(
    r"^(?:و\s*)?(?:قال\s+[^\n:،]{2,30}\s*:\s*(?:و\s*)?(?:قال\s+[^\n:،]{2,25}\s*:\s*)?|"
    r"قلت\s+لقتيبه\s+بن\s+سعيد\s*:\s*|"
    r"وسالت\s+محمد\s+بن\s+اسماعيل\s+عن\s+هذا\s+الحديث[،,\s]+فقال\s*:\s*|"
    r"هكذا\s+|وقد\s+روي\s+هذا\s+الحديث\s+)"
    r"(?=(?:و\s*)?(?:حدثن[اي]|حدثكم|اخبرن[اي]|انبان[اي]|سمعت|سالت\s+يحيي|فلقيت\s+|عن\s|ابن\s+لهيعه))"
)

# Chain-pointer with Ziyadah (inherits Sahabi & marfu from preceding hadith in same chapter!)
CHAIN_POINTER_ZIYADAH_UNVOC_RE = re.compile(
    r"^(?:(?:(?:حدثن[اي]|حدثكم|اخبرن[اي]|انبان[اي]|وحدثن[اي]|واخبرن[اي]|قال\s+[^\n:]{1,25}\s*:?\s*و?حدثن[اي])[^\n]*?)?"
    r"(?:وبهذا\s+الاسناد|بهذا\s+الاسناد|في\s+هذا\s+الاسناد|بمثل\s+هذا\s+الاسناد|باسناده(?:\s+ومعناه|\s+ونحوه)?|"
    r"بهذا\s+الحديث(?:\s+بمعناه)?|نحو\s+(?:حديث\s+[^\n،:]{2,25}|هذا\s+الحديث(?:\s+بمعناه)?)|"
    r"مثل\s+حديث\s+[^\n،:]{2,25}|بمعناه|بمثله|مثله|نحوه))"
    r"\s*[،,\.:؛\-\n]*\s*"
    r"((?:قال(?:\s+فيه|\s+في\s+[^\n:]{2,25})?|قالت|وقال(?:\s+في\s+اخره)?|فقال|زاد(?:\s+فيه|\s+[^\n:]{1,20})?|"
    r"وزاد(?:\s+فيه)?|الا\s+انه|غير\s+انه|ان\s+رسول|ان\s+النبي|عن\s+النبي|عن\s+رسول|:|\").*)$",
    re.DOTALL,
)

# Pure secondary-chain ref-only stubs (folded into preceding hadith's internal_takhrij)
REF_ONLY_END_RE = re.compile(
    r"(?:(?:بمثله|مثله|نحوه|بنحوه|بمعناه|نحو\s+هذا(?:\s+الحديث(?:\s+بمعناه)?)?|"
    r"مثل\s+هذا(?:\s+الحديث)?|بهذا\s+المعني|بهذا\s+الاسناد|بهذا\s+الحديث|بهذا\s+الخبر|"
    r"هذا\s+الحديث|بذلك|بهذا|باسناده\s+ومعناه|باسناده\s+ونحوه|باسناده\s+مثله|باسناده\s+نحوه|"
    r"بمثل\s+حديث(?:\s+\S+){0,3}|بنحو\s+حديث(?:\s+\S+){0,3}|بمعني\s+حديث(?:\s+\S+){0,3}|"
    r"نحو\s+حديث(?:\s+\S+){0,3}|مثل\s+حديث(?:\s+\S+){0,3}|نحو|"
    r"فذكر\s+(?:نحوه|مثله|الحديث|هذا\s+الحديث)|وساق\s+الحديث|"
    r"عن\s+النبي\s+صلي\s+الله\s+عليه\s+وسلم|عن\s+رسول\s+الله\s+صلي\s+الله\s+عليه\s+وسلم)"
    r"(?:\s+(?:مختصرا|سواء|مرسلا|موقوفا|ولم\s+يرفعه|ولم\s+يذكر\s+فيه\s+[^\.\n]{2,35}|اتم\s+منه))?)\s*$"
)
HADDATHANA_BITHALIK_STUB_RE = re.compile(
    r"^(?:و\s*)?(?:حدثنا|اخبرنا|انبانا)\s+(?:بذلك|بذاك)\b"
)
PURE_BARE_CHAIN_ONLY_RE = re.compile(
    r"^(?:هكذا\s+)?(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|وحدثنا|واخبرنا)\s+"
    r"(?:(?:قال\s*:?\s*)?(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|عن)\s+[^\n:]{2,35}\s*){1,6}$"
)
ZIYADAH_IN_STUB_RE = re.compile(
    r"(?:غير\s+انه|الا\s+انه|الا\s+ان|وزاد|زاد\s+فيه|وزادت|وقال\s+فيه|وفيه\s*:|ولفظه|ليس\s+فيه\s+ذكر)"
)

# Qudsi & Prophetic anchors (applied AFTER replacing ﴿...﴾ with __QURAN__ and expanding ligatures!)
QUDSI_UNVOC_RE = re.compile(
    r"(?:يرويه\s+عن\s+ربه|فيما\s+يروي\s+عن\s+(?:الله|ربه)|فيما\s+يرويه\s+عن\s+(?:الله|ربه)|"
    r"(?<!كما )(?:قال|يقول)\s+الله\s+(?:تعالي|عز\s+وجل|تبارك\s+وتعالي|سبحانه\s+وتعالي)"
    r"(?!\s*(?:فيه\s*)?[\-–—:،«\"\s]*(?:﴿|__QURAN__))|"
    r"(?<!ماذا )(?:قال|يقول)\s+ربكم\b(?!\s*[؟\?])|"
    r"(?<!كما )قال\s+تبارك\s+وتعالي(?!\s*(?:فيه\s*)?[\-–—:،«\"\s]*(?:﴿|__QURAN__)))"
)
PROPHET_ANCHOR_NORM_RE = re.compile(
    r"(?:رسول\s+الله|النبي|صلي\s+الله\s+عليه\s+وسلم|نبي\s+الله|يرفعه)"
)
ISNAD_STARTER_NORM_RE = re.compile(
    r"^(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|انباني|وحدثنا|واخبرنا|سمعت|عن |قال )"
)
KNOWN_TABIIN_SPEAKER_RE = re.compile(
    r"^(?:سفيان|ابراهيم|الشعبي|الحسن|عطاء|مجاهد|قتاده|الزهري|ابن سيرين|مسروق|"
    r"علقمه|الاسود|سعيد بن جبير|سعيد بن المسيب|طاوس|مكحول|عمر بن عبد العزيز|"
    r"مالك|الاوزاعي|الشافعي|احمد|ابو حنيفه|شريح|ابن شهاب|نافع|عكرمه|القاسم|"
    r"عبيد الله بن عبد الله|سالم|عامر|يحيي بن ابي كثير|ابو قلابه|ابو العاليه|"
    r"ربيعه|معمر|شعبه|وكيع|سعيد بن عبد العزيز|ميمون بن مهران|الوليد|عروه|ابي المليح|ابو المليح)\b"
)
SAHABI_SUBJECT_IN_MATN_RE = re.compile(
    r"(?:\b[وفبلك]?(?:ابن عباس|ابن عمر|ابن عمرو|ابن مسعود|عمر بن الخطاب|ابو بكر|ابي بكر|"
    r"عثمان|عائشه|ام سلمه|انس بن مالك|بلال|ابي هريره|ابو هريره|جابر بن عبد الله|"
    r"ابي سعيد|حذيفه|معاذ|زيد بن ثابت|علي بن ابي طالب|سعد بن ابي وقاص|ابي ذر|"
    r"ابي موسي|ابي الدرداء|ابن الزبير|معاويه|عقبه بن عامر|ام عطيه|اسماء|ام حبيبه)\b|"
    r"قال\s+عبد\s+الله\b|قال\s+عمر\b|قال\s+علي\b)"
)

# Dar al-Risalah Newline-Before-Sahabi line opener (79.5% of all Tirmidhi hadiths!)
SAHABI_LINE_START_UNVOC_RE = re.compile(
    r"^(?:و\s*)?(?:انه\s+سمع|انها\s+سمعت|انه\s+راي|انها\s+رات|عن|ان|سمعت|حدثتن[اي]|حدثن[اي]|اخبرتن[اي]|اخبرن[اي]|"
    r"قال|قالت|شهدت|اتيت|رايت|سالت|خطبنا|خطب)\s+"
    r"([^\n،:؛\"\(\-﴿]{2,55}?)"
    r"(?=(?:\s*[\uFD41-\uFD45\uFD4D]|\s+رضي\s+الله\s+عن(?:ه|ها|هما|هم|هن))?"
    r"(?:\s*[-–—\(][^\n]{1,40}[-–—\)])?"
    r"\s*(?:،\s*)?(?::|﴿|\bقال\b|\bقالت\b|\bيقول\b|\bتقول\b|\bان\s|\bانه\s|\bانها\s|\bانهما\s|\bعن\s+(?:النبي|رسول\s+الله)|"
    r"\bيحدث|\bتحدث|\bسمع\s|\bسمعت\s|\bراي\s|\bرايت\s|\bكان\s|\bكانت\s|\bصلي\s|\bصلت\s|\bنهي\s|\bامر\s|\bسئل\s|\bسئلت\s|"
    r"\bسال\s|\bسالت\s|\bدخل\s|\bدخلت\s|\bخرج\s|\bخرجت\s|\bاتي\s|\bاتت\s|\bاتيت\s|\bجاء\s|\bجاءت\s|\bقدم\s|\bقدمت\s|"
    r"\bتوضا\s|\bجلبت\s|\bكنت\s|\bكنا\s|\bاخبر\s|\bاخبرت\s|\bاخبرته|\bحدثه|\bحدثها|\bارسل\s|\bارسلت\s|\bبعث\s|\bبعثت\s|"
    r"\bبمعني|\bبهذا|\bبمثله|\bنحوه|\bبنحوه|\bمثله|\bيرفعه|\bيبكي|\bفي\s+حديث|\bقيل\s+له|\bتذاكروا|\bكره\b))"
)

ISNAD_ONLY_LINE_NORM_RE = re.compile(
    r"^(?:حدثنا|حدثني|حدثكم|حدثناه|اخبرنا|اخبرني|انبانا|انباني|"
    r"وحدثنا|واخبرنا|واخبرني|قرات\s+علي|قري\s+علي|كتب\s+الي|"
    r"عن\s|سمعت\s+\S+\s+يحدث|وسمعت\s+\S+\s+يحدث|"
    r"قال\s+[^\s]{2,20}\s*:\s*و?حدثن|قال\s+[^\n]{2,45}فحدثني|"
    r"ابن\s+لهيعه\s+عن\b|سالت\s+يحيي\s+بن\s+سعيد)"
)
PURE_ISNAD_TAIL_LINE_NORM_RE = re.compile(r"^(?:عن\s+[^\.\":]{2,65})$")

NON_SAHABI_WORDS_RE = re.compile(
    r"^(?:النبي|رسول الله|نبي الله|الله|ربه|صلاه|صيام|زكاه|حج|وضوء|غسل|نكاح|طلاق|بيع|"
    r"التمر|الزبيب|قوله|حديث|حديث ابي|باب|شيء|رجلين|الناس|اهل الجاهليه|ما |ان |لا |"
    r"الجمعه|العيد|الوتر|القنوت|الاذان|الاقامه|الطهاره|الماء|الدعاء|الصلاه|الزكاه|الصوم|هذا الحديث)$"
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
    s = re.sub(r"\s*﴿.*$", "", s).strip(" ،,:؛.-ـ")
    s = re.sub(
        r"\s+(?:عن|أن|أَنَّ)\s+(?:النَّ?بِ?يِّ?|رَ?سُ?ولِ?\s+اللَّ?هِ?).*$", "", s
    ).strip(" ،,:؛.-ـ")
    s = re.sub(
        r"\s+(?:ي[\u064B-\u065F]*ب[\u064B-\u065F]*ل[\u064B-\u065F]*غ[\u064B-\u065F]*\s+ب[\u064B-\u065F]*ه[\u064B-\u065F]*|"
        r"ر[\u064B-\u065F]*ف[\u064B-\u065F]*ع[\u064B-\u065F]*ه[\u064B-\u065F]*\s+[إا][\u064B-\u065F]*ل[\u064B-\u065F]*[ىي])\s+"
        r"(?:الن[\u064B-\u065F]*ب[\u064B-\u065F]*ي|ر[\u064B-\u065F]*س[\u064B-\u065F]*ول).*$",
        "",
        s,
    ).strip(" ،,:؛.-ـ")
    s = re.sub(r"\s+(?:في\s+هذا\s+(?:الخبر|الحديث)|عن\s+هذا\s+القول)\s*$", "", s).strip(" ،,:؛.-ـ")
    s = re.sub(
        r"\s+(?:رَفَعَهُ|رفعه|يَرفَعُهُ|يرفعه|رِوَايةً|رواية|روايةً|نَحْوَهُ|نحوه|بمثله|مثله|به|موقوفا|موقوفًا|مرسلا|مرسلًا)\s*$",
        "",
        s,
    ).strip(" ،,:؛.-ـ")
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
    if re.match(r"^(?:صلاه|صيام|التمر|حديث|حديثا|رجلين|الناس|ان اهل|هذا الحديث)\b", sn):
        return ""
    return s[:80]


@dataclass
class _ParaLine:
    """A logical paragraph within a hadith block, possibly stitched across a page wrap."""

    text: str
    page_refs: list[tuple[int, int]] = field(default_factory=list)
    start_page_idx: int = 0
    end_page_idx: int = 0


def _merge_wrapped_lines(
    line_records: list[tuple[int, str]],
    fn_map: dict[tuple[int, int], str],
) -> list[_ParaLine]:
    """Rejoin mid-sentence page wraps (e.g. #37 p246->p247 'أمامة؟') while preserving exact per-page refs."""
    paras: list[_ParaLine] = []
    for p_idx, ln in line_records:
        refs = extract_page_markers_from_text(ln, p_idx, fn_map, marker_style="caret")
        if paras and p_idx > paras[-1].end_page_idx:
            prev = paras[-1]
            prev_t = prev.text.strip()
            cur_unvoc = strip_diacritics(ln).translate(ARABIC_CHAR_MAP).strip()
            prev_norm = normalize_ar(prev_t)
            # Only join across page boundary if previous line clearly ended mid-sentence
            # AND is NOT an isnad-only line followed by a Newline-Before-Sahabi line
            # AND current line is NOT a clear Tirmidhi commentary starter!
            is_isnad_then_sahabi = (
                ISNAD_ONLY_LINE_NORM_RE.match(prev_norm)
                and not PROPHET_ANCHOR_NORM_RE.search(prev_norm)
                and SAHABI_LINE_START_UNVOC_RE.match(cur_unvoc)
            )
            if (
                not SENTENCE_END_RE.search(prev_t)
                and not is_isnad_then_sahabi
                and not TIRMIDHI_COMMENT_START_UNVOC_RE.match(cur_unvoc)
                and not POST_VERDICT_TIRMIDHI_RE.match(cur_unvoc)
            ):
                prev.text = f"{prev_t} {ln.strip()}"
                prev.end_page_idx = p_idx
                for r in refs:
                    if r not in prev.page_refs:
                        prev.page_refs.append(r)
                continue
        paras.append(_ParaLine(text=ln, page_refs=list(refs), start_page_idx=p_idx, end_page_idx=p_idx))
    return paras


def _separate_tirmidhi_commentary(
    paras: list[_ParaLine],
    fn_map: dict[tuple[int, int], str],
) -> tuple[list[_ParaLine], list[_ParaLine]]:
    """Split a hadith's logical paragraphs into (body_paras, tirmidhi_commentary_paras)."""
    if not paras:
        return [], []

    seen_verdict_fn = False
    for idx, para in enumerate(paras):
        unvoc = strip_diacritics(para.text).translate(ARABIC_CHAR_MAP).strip()

        # Check line-start commentary markers (never split line 0 unless inline verdict after (^N).)
        if idx > 0:
            is_comment = bool(TIRMIDHI_COMMENT_START_UNVOC_RE.match(unvoc))
            if not is_comment and seen_verdict_fn and POST_VERDICT_TIRMIDHI_RE.match(unvoc):
                is_comment = True
            if is_comment:
                before_text = "\n".join(p.text for p in paras[:idx])
                if len(normalize_ar(before_text).split()) >= 3:
                    return paras[:idx], paras[idx:]

        # Check inline Tirmidhi verdict appended on the SAME line right after '(^N).' or '.'
        m_inl = INLINE_TIRMIDHI_VERDICT_UNVOC_RE.search(unvoc)
        if m_inl:
            orig_cut = _map_clean_pos_to_orig(para.text, m_inl.start(1))
            before_part = para.text[:orig_cut].rstrip(" \t-ـ")
            after_part = para.text[orig_cut:].strip()
            before_all = paras[:idx] + (
                [
                    _ParaLine(
                        text=before_part,
                        page_refs=extract_page_markers_from_text(
                            before_part, para.start_page_idx, fn_map, marker_style="caret"
                        )
                        or list(para.page_refs),
                        start_page_idx=para.start_page_idx,
                        end_page_idx=para.end_page_idx,
                    )
                ]
                if before_part
                else []
            )
            if len(normalize_ar("\n".join(p.text for p in before_all)).split()) >= 3:
                after_refs = [
                    r
                    for r in para.page_refs
                    if r not in (before_all[-1].page_refs if before_all else [])
                ]
                comm_all = [
                    _ParaLine(
                        text=after_part,
                        page_refs=after_refs,
                        start_page_idx=para.end_page_idx,
                        end_page_idx=para.end_page_idx,
                    )
                ] + paras[idx + 1 :]
                return before_all, comm_all

        # Track whether a primary Arna'ut grading footnote has already closed the Matn
        if any(_score_verdict_candidate(fn_map.get(k, "")) >= 60 for k in para.page_refs):
            seen_verdict_fn = True

    return paras, []


def classify_tirmidhi_inline_verdict(commentary_text: str) -> tuple[TirmidhiInlineTier, str]:
    """Extract Imam al-Tirmidhi's own inline verdict from his post-hadith commentary.

    Returns (tier, concise_arabic_verdict_sentence).
    Strictly distinguishes:
      - 'sahih': 'حديث صحيح', 'حسن صحيح', 'صحيح غريب', 'أصح شيء في الباب وأحسن'
      - 'hasan': 'حديث حسن', 'حسن غريب', 'غريب حسن', 'حسن صالح', 'حديث جيد', 'ليس بإسناده بأس'
      - 'weak': explicit weakening ('ليس بصحيح', 'لا يصح', 'منكر', 'ضعيف', 'مضطرب', 'مرسل', 'غير محفوظ', ...)
      - 'gharib_only': 'حديث غريب' / 'لا نعرفه إلا...' WITHOUT 'حسن' or 'صحيح' (NOT an authentication!)
      - 'none': commentary has no explicit grading sentence (only 'وفي الباب' or fiqh/narrator notes).
    """
    if not commentary_text or not commentary_text.strip():
        return "none", ""

    cleaned = strip_body_footnote_markers(commentary_text)
    verdict_candidates: list[tuple[str, str]] = []
    for raw_ln in cleaned.splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        ln_norm = re.sub(r"\s+", " ", normalize_ar(ln)).strip()
        if re.match(
            r"^(?:و\s*)?(?:قال\s+ابو\s+عيسي\s*:\s*)?"
            r"(?:هذا\s+(?:حديث|الحديث|اسناد)|"
            r"حديث\s+(?:حسن|صحيح|غريب|ضعيف|منكر|ليس|لا\s+يصح|لا\s+نعرفه|مضطرب|مرسل|موقوف)|"
            r"حديث\s+[^\.\n]{2,50}?(?:\bحديث\b|اصح\s+شيء|احسن\s+شيء|لا\s+يروي|لا\s+نعرفه|ليس\s+(?:هو|بصحيح|بالقوي|بذاك|اسناده))|"
            r"اسناده\s+|ليس\s+اسناده|وليس\s+اسناده|ليس\s+باسناده|لا\s+نعرف\s+هذا\s+الحديث|لا\s+نعرفه\s+الا)",
            ln_norm,
        ):
            # Take first sentence for clean display & accurate classification
            m_dot = re.search(r"\.(?:\s|$)", ln)
            sent_orig = ln[: m_dot.end()].strip() if m_dot else ln
            sent_norm = re.sub(r"\s+", " ", normalize_ar(sent_orig)).strip()
            verdict_candidates.append((sent_norm, sent_orig[:160]))

    if not verdict_candidates:
        return "none", ""

    v_norm, v_orig = verdict_candidates[0]
    head = v_norm[:145]

    # Guard: if first sentence is a comparative note on ANOTHER narrator's hadith ('حديث <سمرة> في صلاة الوسطى'
    # when main verdict already appeared earlier, we already picked verdict_candidates[0]!).
    # Check explicit 'حسن صحيح' / 'صحيح' FIRST (taking care against 'ليس بصحيح' / 'لا يصح' / 'غير صحيح'!)
    is_negated_sahih = bool(
        re.search(r"(?:ليس\s+(?:هو\s+)?بصحيح|ليس\s+اسناده\s+بصحيح|غير\s+صحيح|لا\s+يصح)", head)
    )
    if not is_negated_sahih and re.search(
        r"(?:حسن\s+صحيح|صحيح\s+حسن|صحيح\s+غريب|حديث\s+صحيح|اسناده\s+صحيح|هو\s+صحيح|"
        r"اصح\s+شيء\s+في\s+(?:هذا\s+)?الباب\s+واحسن|احسن\s+شيء\s+في\s+(?:هذا\s+)?الباب\s+واصح)",
        head,
    ):
        return "sahih", v_orig

    # Check explicit 'حسن' / 'حسن غريب' / 'غريب حسن' / 'جيد' / 'ليس بإسناده بأس'
    is_negated_hasan = bool(re.search(r"(?:ليس\s+بحسن|غير\s+حسن)", head))
    if not is_negated_hasan and re.search(
        r"(?:حديث\s+حسن|حسن\s+غريب|غريب\s+حسن|حسن\s+صالح|اسناده\s+حسن|اسناد\s+حسن|"
        r"حديث\s+جيد|جيد\s+غريب|ليس\s+باسناده\s+باس)",
        head,
    ):
        # Guard against '#1175 ليس بإسناده بأس ولكن لا نعرف وجه هذا الحديث' (still mild authentication -> hasan)
        return "hasan", v_orig

    # Explicit weakening by Imam al-Tirmidhi
    if re.search(
        r"(?:ليس\s+(?:هو\s+)?بصحيح|لا\s+يصح|حديث\s+منكر|\bمنكر\b|موضوع|باطل|حديث\s+ضعيف|اسناده\s+ضعيف|"
        r"ليس\s+اسناده\s+ب(?:صحيح|القوي|ذاك|متصل|ذلك|قائم)|ليس\s+بذاك|ليس\s+بالقوي|ليس\s+هو\s+بالقوي|"
        r"فيه\s+اضطراب|في\s+اسناده\s+اضطراب|اضطرب|مضطرب|في\s+اسناده\s+مقال|مرسل\b|"
        r"غير\s+محفوظ|ليس\s+بمحفوظ|اسناد\s+مجهول|يضعف\s+في\s+الحديث|ذاهب\s+الحديث|"
        r"ضعيف\s+عند\s+اهل\s+الحديث|لا\s+نعرفه\s+مرفوعا)",
        head,
    ):
        return "weak", v_orig

    # Plain 'غريب' without 'حسن'/'صحيح' -> NOT an authentication!
    if re.search(r"(?:\bغريب\b|لا\s+نعرفه\s+الا|لا\s+نعرف\s+هذا\s+الحديث\s+الا|لا\s+يروي\s+الا|تفرد\s+به)", head):
        return "gharib_only", v_orig

    return "none", v_orig


def _reconcile_tirmidhi_and_arnaut(
    arnaut: ArnautVerdict,
    tirm_tier: TirmidhiInlineTier,
    tirm_phrase: str,
) -> ArnautVerdict:
    """Reconcile Shu'ayb al-Arna'ut's footnote grade with Imam al-Tirmidhi's inline judgment.

    Enforces the locked Scholarly Policy:
      1. If Arna'ut weakens (daif_consensus) BUT Imam al-Tirmidhi authenticates/improves (sahih/hasan)
         -> NEVER drop! Promote to 'mukhtalaf' (auth='الترمذي', weakeners=['شعيب الأرنؤوط', ...], max 3).
      2. If Arna'ut weakens AND Tirmidhi says 'gharib_only' / 'weak' / 'none' -> stay 'daif_consensus'.
      3. If Arna'ut is 'unknown' and Tirmidhi gave an explicit grade -> inherit Tirmidhi's grade.
      4. Always preserve concise Tirmidhi verdict text in grade_note_ar for full researcher transparency.
    """
    note = arnaut.grade_note_ar.strip()
    if tirm_phrase:
        tirm_tag = f"حكم الترمذي: {tirm_phrase}"
        note = f"{note} | {tirm_tag}" if note else tirm_tag

    auth_by = arnaut.grade_authenticated_by.strip()
    weaks = list(arnaut.grade_weakened_list)

    def _add_auth(who: str) -> str:
        if not auth_by:
            return who
        if who in auth_by:
            return auth_by
        return f"{auth_by}، {who}"

    def _add_weak(who: str) -> list[str]:
        out = list(weaks)
        if who not in out and len(out) < 3:
            out.append(who)
        return out[:3]

    # Case 1: Arna'ut weak vs Tirmidhi authentic/hasan -> MUKHTALAF RESCUE!
    if arnaut.grade_tier == "daif_consensus" and tirm_tier in ("sahih", "hasan"):
        if "شعيب الأرنؤوط" not in weaks:
            weaks = ["شعيب الأرنؤوط"] + weaks
        return ArnautVerdict(
            grade_tier="mukhtalaf",
            grade_authenticated_by=_add_auth("الترمذي"),
            grade_weakened_list=weaks[:3],
            grade_note_ar=note,
            drop_reason="",
            is_mawquf_hint=arnaut.is_mawquf_hint,
            is_maqtu_hint=arnaut.is_maqtu_hint,
            is_mursal_hint=arnaut.is_mursal_hint,
            needs_prev_inherit=arnaut.needs_prev_inherit,
            verdict_footnote_raw=arnaut.verdict_footnote_raw,
        )

    # Case 2: Arna'ut weak + Tirmidhi weak -> consensus weak (record Tirmidhi among weakeners)
    if arnaut.grade_tier == "daif_consensus":
        if tirm_tier == "weak":
            weaks = _add_weak("الترمذي")
        return ArnautVerdict(
            grade_tier="daif_consensus",
            grade_authenticated_by="",
            grade_weakened_list=weaks[:3],
            grade_note_ar=note,
            drop_reason=arnaut.drop_reason or "explicit_weak:arnaut",
            is_mawquf_hint=arnaut.is_mawquf_hint,
            is_maqtu_hint=arnaut.is_maqtu_hint,
            is_mursal_hint=arnaut.is_mursal_hint,
            needs_prev_inherit=arnaut.needs_prev_inherit,
            verdict_footnote_raw=arnaut.verdict_footnote_raw,
        )

    # Case 3: Arna'ut already mukhtalaf -> enrich with Tirmidhi's side
    if arnaut.grade_tier == "mukhtalaf":
        if tirm_tier in ("sahih", "hasan"):
            auth_by = _add_auth("الترمذي")
        elif tirm_tier == "weak":
            weaks = _add_weak("الترمذي")
        return ArnautVerdict(
            grade_tier="mukhtalaf",
            grade_authenticated_by=auth_by or "الترمذي",
            grade_weakened_list=(weaks or ["شعيب الأرنؤوط"])[:3],
            grade_note_ar=note,
            drop_reason="",
            is_mawquf_hint=arnaut.is_mawquf_hint,
            is_maqtu_hint=arnaut.is_maqtu_hint,
            is_mursal_hint=arnaut.is_mursal_hint,
            needs_prev_inherit=arnaut.needs_prev_inherit,
            verdict_footnote_raw=arnaut.verdict_footnote_raw,
        )

    # Case 4: Arna'ut sahih / hasan
    if arnaut.grade_tier in ("sahih", "hasan"):
        if tirm_tier in ("sahih", "hasan"):
            auth_by = _add_auth("الترمذي")
        elif tirm_tier == "weak":
            weaks = _add_weak("الترمذي")
        return ArnautVerdict(
            grade_tier=arnaut.grade_tier,
            grade_authenticated_by=auth_by or "شعيب الأرنؤوط",
            grade_weakened_list=weaks[:3],
            grade_note_ar=note,
            drop_reason="",
            is_mawquf_hint=arnaut.is_mawquf_hint,
            is_maqtu_hint=arnaut.is_maqtu_hint,
            is_mursal_hint=arnaut.is_mursal_hint,
            needs_prev_inherit=arnaut.needs_prev_inherit,
            verdict_footnote_raw=arnaut.verdict_footnote_raw,
        )

    # Case 5: Arna'ut unknown -> fall back to Imam al-Tirmidhi's explicit inline verdict
    if tirm_tier == "sahih":
        return ArnautVerdict(
            grade_tier="sahih",
            grade_authenticated_by="الترمذي",
            grade_note_ar=note,
            is_mawquf_hint=arnaut.is_mawquf_hint,
            is_maqtu_hint=arnaut.is_maqtu_hint,
            is_mursal_hint=arnaut.is_mursal_hint,
            verdict_footnote_raw=arnaut.verdict_footnote_raw,
        )
    if tirm_tier == "hasan":
        return ArnautVerdict(
            grade_tier="hasan",
            grade_authenticated_by="الترمذي",
            grade_note_ar=note,
            is_mawquf_hint=arnaut.is_mawquf_hint,
            is_maqtu_hint=arnaut.is_maqtu_hint,
            is_mursal_hint=arnaut.is_mursal_hint,
            verdict_footnote_raw=arnaut.verdict_footnote_raw,
        )
    if tirm_tier == "weak":
        return ArnautVerdict(
            grade_tier="daif_consensus",
            grade_weakened_list=["الترمذي"],
            grade_note_ar=note,
            drop_reason="tirmidhi_weak_no_auth",
            is_mawquf_hint=arnaut.is_mawquf_hint,
            is_maqtu_hint=arnaut.is_maqtu_hint,
            is_mursal_hint=arnaut.is_mursal_hint,
            verdict_footnote_raw=arnaut.verdict_footnote_raw,
        )

    return ArnautVerdict(
        grade_tier="unknown",
        grade_note_ar=note,
        is_mawquf_hint=arnaut.is_mawquf_hint,
        is_maqtu_hint=arnaut.is_maqtu_hint,
        is_mursal_hint=arnaut.is_mursal_hint,
        verdict_footnote_raw=arnaut.verdict_footnote_raw,
    )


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
        r"(?:[\"«﴿]|قال\s*:\s*(?:رايت|قدمت|دخلت|كتبت|قلت|كان|كنا|لا باس|انما|يعني|ان شاء)|"
        r"انه\s+كان|انها\s+كانت|ان\s+[^\s]{2,25}\s+(?:كان|كانت|صلي|يلبس|يقرا|كره))",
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
            r"رايت\b|قدمت\b|دخلت\b|كتبت\b|قلت\b|سالت\b|صلي\b|يلبس\b|يقرا\b|ينكر\b|كره\b))",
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
            r"(?:حدثن[اي]|اخبرن[اي]|عن)\s+((?:(?!\s(?:حدثن[اي]|اخبرن[اي]|عن)\s)[^\n،:؛\"«\-]){2,40}?)\s*[،,]?\s*(?=قال\b|قالت\b|كان\b|ليس\b|سالت\b)",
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


def _extract_tirmidhi_sahabi_and_matn(
    block_text: str,
    *,
    prev_sahabi: str = "",
    same_chapter_as_prev: bool = False,
) -> tuple[str, str, bool]:
    """Hybrid Dar al-Risalah isnad stripper tuned for Jami' al-Tirmidhi (79.5% Newline-Before-Sahabi)."""
    text = block_text.strip()
    if not text:
        return "", "", False

    # Step 0: Strip leading shaykh/compiler isnad wrappers ('قال محمود: وحدثنا...', 'قلت لقتيبة: حدثكم...')
    unvoc0 = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    m_lead = LEADING_SHAYKH_ISNAD_PREFIX_RE.match(unvoc0)
    if m_lead:
        cut0 = _map_clean_pos_to_orig(text, m_lead.end())
        rest0 = text[cut0:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(rest0).split()) >= 4:
            text = rest0

    # Special case: Zaynab bint Abi Salamah's triad (#1234, #1235, #1236) whose shared isnad sits in #1233
    unvoc_z = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    if re.match(r"^قالت\s+زينب\s*:", unvoc_z):
        if "ام حبيبه" in unvoc_z[:90]:
            return "أم حبيبة", text, False
        if "زينب بنت جحش" in unvoc_z[:90]:
            return "زينب بنت جحش", text, False
        if "ام سلمه" in unvoc_z[:90]:
            return "أم سلمة", text, False
        return "زينب بنت أبي سلمة", text, False

    # Special case: Continuation of preceding Sahabi without repeated isnad (#3706 'قال: وقال رسول الله ﷺ:', #3634 'قال: "كان ملك..."')
    if re.match(r"^(?:قال|قالت)\s*:\s*(?:و(?:قال|قالت)\s+(?:رسول\s+الله|النبي)\b|[\"«])", unvoc_z):
        if same_chapter_as_prev and prev_sahabi:
            return prev_sahabi, text, True

    # Special case: Direct Tabi'i narrative opening naming the Sahabi ('[قال معدان:] فلقيت أبا الدرداء، فسألته...') (#315, #390)
    m_laq = re.match(
        r"^(?:قال\s+[^\s:]{2,20}\s*:\s*)?ف?لقيت\s+([^\n،:؛]{2,35}?)(?:\s+بمكه)?\s*[،,]\s*فسالته",
        unvoc_z,
    )
    if m_laq:
        sah_laq = _clean_sahabi(
            text[
                _map_clean_pos_to_orig(text, m_laq.start(1)) : _map_clean_pos_to_orig(
                    text, m_laq.end(1), include_diac=True
                )
            ]
        )
        if sah_laq:
            return sah_laq, text, False

    # Special case: '#3102 وأخبرني محمد بن إسماعيل... حدثنا سفيان بن عيينة في تفسير حديث..., قال:\n...'
    m_tafsir = re.match(
        r"^(?:و\s*)?(?:اخبرن[اي]|حدثن[اي]).{5,140}?(?:حدثن[اي]|اخبرن[اي]|عن)\s+([^\n،:؛]{2,35}?)\s+في\s+تفسير\s+[^\n:]{2,45}\s*[،,]?\s*قال\s*:\s*(.*)$",
        unvoc_z,
        re.DOTALL,
    )
    if m_tafsir:
        sah_t = _clean_sahabi(
            text[
                _map_clean_pos_to_orig(text, m_tafsir.start(1)) : _map_clean_pos_to_orig(
                    text, m_tafsir.end(1), include_diac=True
                )
            ]
        )
        matn_t = text[_map_clean_pos_to_orig(text, m_tafsir.start(2)) :].strip()
        if sah_t and len(normalize_ar(matn_t).split()) >= 3:
            return sah_t, matn_t, False

    # Step 1: Handle Tahwil ('ح') — slice after the LAST 'ح' before Prophet/Matn anchor!
    unvoc_full = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    p_anchor = re.search(
        r"(?:ان|عن)\s+(?:رسول الله|النبي)\b|(?:قال|سمعت|رايت|كان|نهي|امر)\s+(?:رسول الله|النبي)\b|[\uFDFA\uFD4C]",
        unvoc_full,
    )
    tahwil_lim = p_anchor.start() if p_anchor else min(len(unvoc_full), 650)
    tahwils = list(
        re.finditer(
            r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)(?:[\s،.:؛\-\n]+(?:(?:قال\s*:\s*)?و?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|ثنا|نا)))\b",
            unvoc_full[:tahwil_lim],
        )
    )
    working = text
    if tahwils:
        cut_t = _map_clean_pos_to_orig(text, tahwils[-1].start(), include_diac=True)
        cand_after_h = text[cut_t:].lstrip(" \u064B\u064C\u064D\u064E\u064F\u0650\u0651\u0652\u0670،,:؛.-ـ\n")
        cand_after_h = re.sub(r"^(?:\(\s*ح\s*\)|ح)[\s،.:؛\-\n]*(?:قال\s*:\s*)?", "", cand_after_h)
        if len(normalize_ar(cand_after_h).split()) >= 4:
            working = cand_after_h

    # Step 1.5: Handle 'وبهذا الإسناد ...' with Ziyadah or full Matn (#650, #1271, #1347, #1472, #1966...)
    w_unvoc_15 = strip_diacritics(working).translate(ARABIC_CHAR_MAP)
    m_cpz = CHAIN_POINTER_ZIYADAH_UNVOC_RE.match(w_unvoc_15)
    if m_cpz:
        cut_z = _map_clean_pos_to_orig(working, m_cpz.start(1))
        cand_z = working[cut_z:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(cand_z).split()) >= 2 and not ISNAD_LEAK_RE.search(normalize_ar(cand_z)[:80]):
            prefix_part = working[:cut_z]
            prefix_unvoc = strip_diacritics(prefix_part).translate(ARABIC_CHAR_MAP)
            m_pre_sah = re.search(
                r"\bعن\s+([^\n،:؛\-]{2,35}?)\s*[،,]?\s*(?:بهذا|في هذا|باسناده|نحو|مثل)",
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

    # Step 2: Dar al-Risalah Newline-Before-Sahabi golden path (79.5% of Tirmidhi!)
    lines = [ln.strip() for ln in working.splitlines() if ln.strip()]
    if len(lines) >= 2:
        l0_norm = normalize_ar(lines[0])
        if ISNAD_ONLY_LINE_NORM_RE.match(l0_norm) or re.match(r"^وبهذا\s+الاسناد", l0_norm):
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
                # Direct Tabi'i question to Sahabi: 'سألتُ عائشةَ عن خلق رسول الله ﷺ فقالت:...' (#1513, #2135, #3151)
                m_q_sah = re.match(r"^(?:و\s*)?(?:سالت|سالنا|اتيت)\s+([^\n،:؛\"\(\-﴿]{2,35}?)\s+عن\s+", ln_unvoc)
                if m_q_sah:
                    raw_q_sah = ln[
                        _map_clean_pos_to_orig(ln, m_q_sah.start(1)) : _map_clean_pos_to_orig(
                            ln, m_q_sah.end(1), include_diac=True
                        )
                    ]
                    q_sah = _clean_sahabi(raw_q_sah)
                    q_matn = "\n".join(lines[idx:]).strip()
                    if q_sah and len(normalize_ar(q_matn).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(q_matn)[:80]):
                        return q_sah, q_matn, False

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
                    if (
                        sahabi
                        and len(cand_norm.split()) >= 3
                        and not ISNAD_LEAK_RE.search(cand_norm[:80])
                        and not re.match(r"^(?:يقول|تقول|قال|قالت)\s*:?\s*(?:حدثن|اخبرن|انبان)", cand_norm)
                    ):
                        return sahabi, candidate, False
                break

    # Step 3: Standard extractor on working text
    sah, matn = extract_sahabi_and_matn(working)
    sah = _clean_sahabi(sah)
    matn_norm = normalize_ar(matn)

    clipped_before_prophet = bool(
        not sah and re.match(r"^(?:رسول\s+الله|النبي)\b", matn_norm) and len(matn) < len(working) - 10
    )

    # Step 4: Targeted Prophet/Quote boundary fallback when sahabi missing or isnad leaked
    if (not sah or clipped_before_prophet or ISNAD_LEAK_RE.search(matn_norm[:80])) and (
        ISNAD_ONLY_LINE_NORM_RE.match(normalize_ar(working[:90]))
        or re.match(r"^وبهذا\s+الاسناد", normalize_ar(working[:50]))
    ):
        w_unvoc = strip_diacritics(working).translate(ARABIC_CHAR_MAP)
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
    """True for secondary isnad pointers ('بمثله / نحوه / بهذا الإسناد / حدثنا بذلك') with NO independent Matn."""
    if '"' in block_text or "«" in block_text:
        return False
    norm_b = normalize_ar(block_text)
    words = norm_b.split()
    if len(words) > 42:
        return False
    if ZIYADAH_IN_STUB_RE.search(norm_b):
        return False
    if HADDATHANA_BITHALIK_STUB_RE.match(norm_b) and not re.search(
        r"\b(?:قال رسول|قال النبي|ان رسول|ان النبي|كان رسول|كان النبي|نهي|امر|صلي)\b", norm_b
    ):
        return True
    if len(words) <= 22 and PURE_BARE_CHAIN_ONLY_RE.match(norm_b) and not re.search(
        r"\b(?:قال\s+(?:رسول|النبي|كان|لا|ان|من|اذا)|سمعت\s+رسول|سمعت\s+النبي|نهي|امر|صلي|كره)\b", norm_b
    ):
        return True
    return bool(REF_ONLY_END_RE.search(norm_b))


QURAN_BRACKETS_RE = re.compile(r"﴿[^﴾]*﴾")


def _classify_narration_type(
    *,
    matn_orig: str,
    sahabi_name: str,
    raw_block: str,
    verdict: ArnautVerdict,
    inherited_marfu: bool = False,
) -> NarrationType:
    """Classify Tirmidhi narration into marfu / qudsi / mawquf / maqtu / muallaq."""
    # Replace Quranic verse brackets ﴿...﴾ with sentinel __QURAN__ before Qudsi detection so verses like
    # ﴿وَقَالَ رَبُّكُمُ ادْعُونِي﴾ and 'قال الله عز وجل ﴿...﴾' in Kitab al-Tafsir never falsely trigger Qudsi!
    no_quran_matn = QURAN_BRACKETS_RE.sub(" __QURAN__ ", matn_orig)
    expanded_matn = expand_islamic_ligatures(no_quran_matn)
    unvoc_matn = re.sub(r"\s+", " ", strip_diacritics(expanded_matn).translate(ARABIC_CHAR_MAP))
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
            r"^(?:قال|قالت|عن|ان|سمعت|وبهذا|هكذا|وقد|قلت|وسالت)\b", first_line_norm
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
    hadith_num_str: str
    base_num: int
    vol: str | None
    page_num: int | None
    start_page_idx: int
    end_page_idx: int
    chapter_ar: str
    line_records: list[tuple[int, str]] = field(default_factory=list)


@register_parser
class TirmidhiParser(BaseBookParser):
    """Isolated parser for Jami' al-Tirmidhi (1363 — Dar al-Risalah / Shu'ayb al-Arna'ut)."""

    book_id = 1363

    @property
    def expected_hadith_count(self) -> int:
        # 1363.meta.json omits indexes.number_max; verified exact printed count is 1..4300 (4,303 with branches).
        return 4300

    def parse(self) -> list[RawExtractedItem]:
        # Pass 1: Split author pages and stitch all 6,209 caret footnotes (100% 1-to-1 match)
        page_records: list[tuple[int, str | None, int | None, str, str]] = []
        fn_stream: list[tuple[int, str]] = []

        for idx1, vol, page_num, raw_text, default_chapter in self.iter_author_pages(
            skip_non_author=True
        ):
            body, fn_raw = split_risalah_page(raw_text)
            page_records.append((idx1, vol, page_num, body, default_chapter))
            fn_stream.append((idx1, fn_raw))

        fn_map = stitch_risalah_footnotes(fn_stream, marker_style="caret")

        # Pass 2: Segment body stream into numbered hadith blocks while tracking exact inline chapter!
        # Pre-index exact heading levels from meta.indexes.headings (fixes the 41 Level-1 book titles
        # whose <span data-type="title"> in 1363.json omitted data-level="1"!)
        meta_level_by_page_title: dict[tuple[int, str], int] = {}
        meta_level_by_title: dict[str, int] = {}
        for h in self.indexes.get("headings", []):
            h_tit = normalize_ar(clean_raw_markup(str(h.get("title") or ""), preserve_newlines=False))
            h_lvl = int(h.get("level") or 2)
            h_pg = int(h.get("page") or 0)
            if h_tit:
                meta_level_by_page_title[(h_pg, h_tit)] = h_lvl
                if h_lvl == 1 or h_tit not in meta_level_by_title:
                    meta_level_by_title[h_tit] = h_lvl

        blocks: list[_RawBlock] = []
        current: _RawBlock | None = None
        heading_stack: list[tuple[int, str]] = []
        title_fn_keys: set[tuple[int, int]] = set()

        def current_chapter_str(fallback: str) -> str:
            return " > ".join(t for _, t in heading_stack) if heading_stack else fallback

        for idx1, vol, page_num, body, default_chapter in page_records:
            if not body:
                continue

            def _span_to_sentinel(m: re.Match[str]) -> str:
                attrs, inner, trail_fn = m.group(1), m.group(2), m.group(3)
                for k in extract_page_markers_from_text(inner, idx1, fn_map, marker_style="caret"):
                    title_fn_keys.add(k)
                if trail_fn:
                    for k in extract_page_markers_from_text(trail_fn, idx1, fn_map, marker_style="caret"):
                        title_fn_keys.add(k)
                title_clean = strip_body_footnote_markers(
                    clean_raw_markup(inner, preserve_newlines=False)
                ).strip()
                if title_clean.startswith("[") and "]" not in title_clean:
                    title_clean = title_clean.lstrip("[ ").strip()
                if title_clean.endswith("]") and "[" not in title_clean:
                    title_clean = title_clean.rstrip("] ").strip()
                if not title_clean:
                    return "\n"
                t_norm = normalize_ar(title_clean)
                lm = DATA_LEVEL_RE.search(attrs)
                if (idx1, t_norm) in meta_level_by_page_title:
                    lvl = meta_level_by_page_title[(idx1, t_norm)]
                elif lm:
                    lvl = int(lm.group(1))
                elif t_norm in meta_level_by_title:
                    lvl = meta_level_by_title[t_norm]
                elif re.match(r"^(?:ابواب|كتاب)\b", t_norm):
                    lvl = 1
                else:
                    lvl = 2
                return f"\n@@TITLE:{lvl}:{title_clean}@@\n"

            b = TITLE_SPAN_FULL_RE.sub(_span_to_sentinel, body)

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

                if STANDALONE_HEADER_NOISE_RE.match(ls):
                    continue

                num_str: str | None = None
                base_n: int | None = None
                rest_text = ""

                m_sl = SLASH_NUM_LINE_RE.match(ls)
                if m_sl:
                    base_n = int(m_sl.group(1).translate(ARABIC_CHAR_MAP))
                    sub_n = m_sl.group(2).translate(ARABIC_CHAR_MAP)
                    num_str = f"{base_n}/{sub_n}"
                    rest_text = m_sl.group(3).strip()
                else:
                    m_mm = MARGINAL_M_LINE_RE.match(ls)
                    if m_mm:
                        base_n = int(m_mm.group(1).translate(ARABIC_CHAR_MAP))
                        num_str = f"{base_n} (م)"
                        rest_text = m_mm.group(2).strip()
                    else:
                        m_d = DASH_NUM_LINE_RE.match(ls)
                        if m_d:
                            cand_rest = m_d.group(2).strip()
                            if not CHAPTER_TITLE_NORM_RE.match(normalize_ar(cand_rest)):
                                base_n = int(m_d.group(1).translate(ARABIC_CHAR_MAP))
                                num_str = str(base_n)
                                rest_text = cand_rest

                if num_str is not None and base_n is not None:
                    current = _RawBlock(
                        hadith_num_str=num_str,
                        base_num=base_n,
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

        # Pass 3: Rejoin page-wrapped paragraphs & separate Matn vs Imam al-Tirmidhi commentary!
        prepared: list[
            tuple[
                _RawBlock,
                str,
                str,
                list[tuple[int, int]],
                list[tuple[int, int]],
                TirmidhiInlineTier,
                str,
            ]
        ] = []
        for blk in blocks:
            paras = _merge_wrapped_lines(blk.line_records, fn_map)
            body_paras, comm_paras = _separate_tirmidhi_commentary(paras, fn_map)

            body_refs: list[tuple[int, int]] = []
            for p in body_paras:
                for k in p.page_refs:
                    if k not in title_fn_keys and k not in body_refs:
                        body_refs.append(k)
            comm_refs: list[tuple[int, int]] = []
            for p in comm_paras:
                for k in p.page_refs:
                    if k not in title_fn_keys and k not in body_refs and k not in comm_refs:
                        comm_refs.append(k)

            raw_body = "\n".join(p.text for p in body_paras).strip()
            raw_comm = "\n".join(p.text for p in comm_paras).strip()
            tirm_tier, tirm_phrase = classify_tirmidhi_inline_verdict(raw_comm)
            prepared.append((blk, raw_body, raw_comm, body_refs, comm_refs, tirm_tier, tirm_phrase))

        # Pass 4A: Primary Shu'ayb al-Arna'ut verdict classification strictly from body_refs first!
        arnaut_verdicts: list[ArnautVerdict] = []
        verdict_by_num: dict[int, ArnautVerdict] = {}
        first_verdict_in_chapter: dict[str, ArnautVerdict] = {}
        last_verdict: ArnautVerdict | None = None

        for blk, raw_body, raw_comm, body_refs, comm_refs, tirm_tier, tirm_phrase in prepared:
            body_fn_texts = [fn_map[k] for k in body_refs if k in fn_map]
            v = classify_arnaut_verdict(
                body_fn_texts,
                compiler_name="الترمذي",
                prev_verdict=last_verdict,
            )
            # Only check first commentary footnote if body had no grading footnote AND it scores >= 60
            # (and is NOT an editorial note on Tirmidhi's wording like 'في طبعة أحمد شاكر: حسن صحيح')
            if v.grade_tier == "unknown" and comm_refs:
                cand_comm_fns = [
                    fn_map[k]
                    for k in comm_refs[:2]
                    if k in fn_map and _score_verdict_candidate(fn_map[k]) >= 60
                ]
                if cand_comm_fns:
                    v2 = classify_arnaut_verdict(
                        cand_comm_fns[:1],
                        compiler_name="الترمذي",
                        prev_verdict=last_verdict,
                    )
                    if v2.grade_tier != "unknown":
                        v = v2

            arnaut_verdicts.append(v)
            if v.grade_tier != "unknown":
                last_verdict = v
                verdict_by_num[blk.base_num] = v
                first_verdict_in_chapter.setdefault(blk.chapter_ar, v)

        # Pass 4B: Resolve numbered cross-references ('سلف تخريجه برقم N' / 'يأتي تخريجه برقم N' / 'في أول الباب')
        # AND shared-footnote multi-part hadiths (e.g. Zaynab bint Abi Salamah's triad #1234/#1235 -> #1236)
        for idx, (blk, raw_body, raw_comm, body_refs, comm_refs, tirm_tier, tirm_phrase) in enumerate(prepared):
            v = arnaut_verdicts[idx]
            if v.grade_tier != "unknown":
                continue
            if not body_refs and not comm_refs and re.match(r"^قالت\s+زينب\s*:", strip_diacritics(raw_body).translate(ARABIC_CHAR_MAP)):
                for fwd in range(idx + 1, min(len(prepared), idx + 4)):
                    if arnaut_verdicts[fwd].grade_tier != "unknown":
                        tv = arnaut_verdicts[fwd]
                        arnaut_verdicts[idx] = ArnautVerdict(
                            grade_tier=tv.grade_tier,
                            grade_authenticated_by=tv.grade_authenticated_by,
                            grade_weakened_list=list(tv.grade_weakened_list),
                            grade_note_ar=tv.grade_note_ar,
                            drop_reason=tv.drop_reason,
                            needs_prev_inherit=True,
                            verdict_footnote_raw=tv.verdict_footnote_raw,
                        )
                        break
                if arnaut_verdicts[idx].grade_tier != "unknown":
                    continue
            cand_texts = [fn_map[k] for k in (body_refs + comm_refs[:1]) if k in fn_map]
            for ft in cand_texts:
                ref_num = extract_cross_ref_hadith_num(ft)
                if ref_num is not None and ref_num in verdict_by_num:
                    target_v = verdict_by_num[ref_num]
                    arnaut_verdicts[idx] = ArnautVerdict(
                        grade_tier=target_v.grade_tier,
                        grade_authenticated_by=target_v.grade_authenticated_by,
                        grade_weakened_list=list(target_v.grade_weakened_list),
                        grade_note_ar=v.grade_note_ar or f"إحالة إلى #{ref_num}: {target_v.grade_note_ar[:160]}",
                        drop_reason=target_v.drop_reason,
                        is_mawquf_hint=v.is_mawquf_hint or target_v.is_mawquf_hint,
                        is_maqtu_hint=v.is_maqtu_hint or target_v.is_maqtu_hint,
                        is_mursal_hint=v.is_mursal_hint or target_v.is_mursal_hint,
                        needs_prev_inherit=True,
                        verdict_footnote_raw=ft[:400],
                    )
                    verdict_by_num[blk.base_num] = arnaut_verdicts[idx]
                    break
                if "في اول الباب" in normalize_ar(ft[:120]) and blk.chapter_ar in first_verdict_in_chapter:
                    target_v = first_verdict_in_chapter[blk.chapter_ar]
                    arnaut_verdicts[idx] = ArnautVerdict(
                        grade_tier=target_v.grade_tier,
                        grade_authenticated_by=target_v.grade_authenticated_by,
                        grade_weakened_list=list(target_v.grade_weakened_list),
                        grade_note_ar=v.grade_note_ar or target_v.grade_note_ar,
                        drop_reason=target_v.drop_reason,
                        is_mawquf_hint=v.is_mawquf_hint or target_v.is_mawquf_hint,
                        is_maqtu_hint=v.is_maqtu_hint or target_v.is_maqtu_hint,
                        is_mursal_hint=v.is_mursal_hint or target_v.is_mursal_hint,
                        needs_prev_inherit=True,
                        verdict_footnote_raw=ft[:400],
                    )
                    break

        # Pass 5: Reconcile Arna'ut x Tirmidhi, strip isnad, fold ref-only stubs, emit RawExtractedItem!
        items: list[RawExtractedItem] = []
        last_accepted_item: RawExtractedItem | None = None
        last_item_any: RawExtractedItem | None = None

        for idx, (blk, raw_body, raw_comm, body_refs, comm_refs, tirm_tier, tirm_phrase) in enumerate(prepared):
            hadith_body = strip_body_footnote_markers(raw_body).strip()
            verdict = _reconcile_tirmidhi_and_arnaut(arnaut_verdicts[idx], tirm_tier, tirm_phrase)

            # Fold pure secondary-chain pointers ('بمثله / نحوه / بهذا الإسناد / بهذا') into preceding accepted hadith
            if (
                _is_ref_only_stub(hadith_body)
                and last_accepted_item is not None
                and verdict.grade_tier != "daif_consensus"
            ):
                last_accepted_item.internal_takhrij.append(
                    {
                        "hadith_num": blk.hadith_num_str,
                        "vol": blk.vol,
                        "page_num": blk.page_num,
                        "chapter_ar": blk.chapter_ar,
                        "reason": "ref_only_stub",
                    }
                )
                continue

            same_ch_prev = bool(last_item_any and last_item_any.chapter_ar == blk.chapter_ar)
            prev_sah = last_item_any.sahabi_name if last_item_any else ""
            prev_was_marfu = bool(
                last_item_any and last_item_any.narration_type in {"marfu", "qudsi"}
            )

            sahabi_name, matn_original, inherited_chain = _extract_tirmidhi_sahabi_and_matn(
                hadith_body,
                prev_sahabi=prev_sah,
                same_chapter_as_prev=same_ch_prev,
            )
            matn_original = strip_body_footnote_markers(matn_original).strip()

            narration_type = _classify_narration_type(
                matn_orig=matn_original,
                sahabi_name=sahabi_name,
                raw_block=hadith_body,
                verdict=verdict,
                inherited_marfu=(inherited_chain and same_ch_prev and prev_was_marfu),
            )

            item = self.make_item(
                hadith_num=blk.hadith_num_str,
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
            if item.grade_tier != "daif_consensus":
                last_accepted_item = item

        return items


if __name__ == "__main__":
    from scripts.pipeline.book_gate_runner import run_book_gate

    passed, _ = run_book_gate(1363)
    raise SystemExit(0 if passed else 2)
