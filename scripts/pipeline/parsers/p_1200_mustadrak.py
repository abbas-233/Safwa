"""Isolated Stage A parser for Al-Mustadrak ala al-Sahihayn (turath_id=1200, rank 13).

Edition: Dar al-Minhaj al-Qawim (al-Fariq al-Ilmi li-Maktab Khidmat al-Sunnah, Damascus, 2018 — 11 vols).
Key empirical features documented in docs/reports/structure/13_1200_mustadrak_structure_report.md:
  - Skips non_author pages (1..152 editorial intro & 5703..6381 indexes/bibliography) and Hakim's
    Muqaddimah (153..155). Author hadith content spans idx1=156..5702 (5,547 pages across vols 1..9).
  - Exact 27,506/27,506 (100.00%) body (^N) <-> footnote (^N) mapping with 453 '=' continuations.
  - Exact 9,061 entries across 1..9,060: 9,059 standard dashed items + #4577 (م) (^٤) + recovered
    unnumbered #2655 (p1676) + disambiguated duplicate #6879 (م) (p4298), with ONLY 1 genuine
    printed gap in the entire 11-volume edition (#6194, p3869).
  - Rejoins 3,222 cross-page wrapped sentences BEFORE separating Hakim's inline/newline commentary
    and before isnad stripping; removes 35 Hakim dictation headers ('إملاءً'), '* * *', '﷽', and
    29 Kitab end colophons.
  - Four-Voice Scholarly Grading Reconciliation (Hakim body + Ithaf-group inheritance x Dhahabi Talkhis
    & Mawdu'at x Ibn Hajar Ithaf/Lisan/Fath + Iraqi + Ibn al-Mulaqqin x Dar al-Minhaj editors):
      * Verified Sahihayn overlaps ('بل أخرجاه / بل انفرد به البخاري/مسلم', guarded against 'نقول: لم يخرجه'
        & non-Sahih works) -> 'sahih' tagged [في الصحيحين]/[في البخاري]/[في مسلم] for Stage B.
      * Severe fabrication/consensus-weak critique (guarded against 'ساقط من النسخ' manuscript variants!)
        with NO non-Hakim authenticator -> quarantined as 'daif_consensus' in _dropped.jsonl.
      * Mild/disputable critique on explicitly-authenticated Hakim hadith OR any non-Hakim authenticator
        opposing a weakener -> preserved as 'mukhtalaf' (1..3 weakeners, zero tarjih).
      * Explicit Hakim authentication (direct or adjacent shared-Ithaf group) unopposed by Dhahabi/Minhaj ->
        'sahih' ('الحاكم (وأقره الذهبي في التلخيص)'), preserving condition-only caveats in grade_note_ar.
      * Truly silent & ungraded Hakim entries (~30%, mostly late unrevised vols & Sahabah biographies) ->
        honestly tagged 'unknown' to inherit verified grades across the 14 books in Stage B!
  - Multi-line converging pre-Matn isnad stripper (874 multi-chain entries + 20 Tahwil 'ح' + OCR typos),
    ref-only stub folding into internal_takhrij, and exact narration_type classification (marfu, qudsi
    with strict Quranic ﴿...﴾ guards, muallaq, mawquf, and maqtu including Vols 5-7 biographical tarajim).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import html
import re
from typing import Any, Literal

from scripts.pipeline.base_parser import BaseBookParser, parse_arabic_int, split_page_footnote
from scripts.pipeline.book_gate_runner import register_parser
from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    DIACRITICS_RE,
    ISNAD_LEAK_RE,
    LIGATURE_RE,
    TAHWIL_RE,
    clean_raw_markup,
    expand_islamic_ligatures,
    extract_sahabi_and_matn,
    normalize_ar,
    strip_diacritics,
)
from scripts.pipeline.common_models import GradeTier, NarrationType, RawExtractedItem

# ---------------------------------------------------------------------------
# 1. Structural, Markup & Footnote Regexes (Dar al-Minhaj 1200)
# ---------------------------------------------------------------------------

AUTHOR_FIRST_HADITH_PAGE = 156  # 1..152 non_author; 153..155 Hakim Muqaddimah; 156 = Kitab al-Iman #1

TITLE_SPAN_FULL_RE = re.compile(
    r'<span\s+data-type="title"([^>]*)>(.*?)</span>(\s*(?:\(\^[٠-٩0-9]{1,2}\)|[-–—:\.])\s*)*',
    re.DOTALL | re.IGNORECASE,
)
DATA_LEVEL_RE = re.compile(r'data-level="(\d+)"', re.IGNORECASE)
TOC_ID_RE = re.compile(r'id="toc-(\d+)"', re.IGNORECASE)

FN_CARET_START_RE = re.compile(r"(?m)^\s*\(\^([٠-٩0-9]{1,2})\)\s*")
BODY_CARET_MARKER_RE = re.compile(r"\(\^([٠-٩0-9]{1,2})\)")
QURAN_BLOCK_RE = re.compile(r"﴿[^﴾]*﴾")

# Standard hadith header + marginal 4577 (م) (^٤) -
HADITH_NUM_LINE_RE = re.compile(
    r"^\s*([٠-٩0-9]{1,5})\s*(?:(\(\s*م\s*\)|مكرر|م)\s*(?:\(\^[٠-٩0-9]{1,2}\)\s*)?)?[-–—]\s*(.*)$"
)
# Specific recovery for unnumbered #2655 on p=1676 (vol 3 pg 469)
UNNUM_2655_LINE_RE = re.compile(r"^\s*وَأَمَّا\s+حَدِيثُ\s+عَمْرِو\s+بْنِ\s+الْعَاصِ\s+فَمَعْرُوفٌ")

STAR_SEP_LINE_RE = re.compile(r"^\s*\*\s*\*\s*\*\s*$")
BASMALAH_ONLY_RE = re.compile(r"^\s*(?:﷽|بسم\s+الله\s+الرحمن\s+الرحيم)\s*$")
KITAB_END_COLOPHON_RE = re.compile(
    r"^(?:هذا\s+)?اخر\s+كتاب\s+[^\n]{2,90}$"
)
# Hakim dictation session headers ('مجالس إملاء المستدرك', 35 occurrences — 27 at L0, 8 at tail!)
HAKIM_IMLA_HEADER_UNVOC_RE = re.compile(
    r"^(?:حدثنا|اخبرنا|انا)\s+الحاكم(?:\s+الفاضل)?\s+ابو\s+عبد\s+الله\s+محمد\s+بن\s+عبد\s+الله\s+الحافظ"
    r"[^\n]{0,120}?املاء[^\n]{0,120}$"
)
HAKIM_IMLA_PREFIX_UNVOC_RE = re.compile(
    r"^(?:حدثنا|اخبرنا|انا)\s+(?:الحاكم(?:\s+الفاضل)?\s+ابو\s+عبد\s+الله\s+محمد\s+بن\s+عبد\s+الله(?:\s*\(\^[0-9]+\))?\s+الحافظ|"
    r"ابو\s+الفضل\s+محمد\s+بن\s+احمد\s+الحاكم\s+الوزير)"
    r"\s*[-–—،,]*\s*املاء[ً]?\s*[-–—،,]*"
    r"(?:(?:في|غره)\s+[^\n،,:]{2,95}[،,:.\s]+)?(?=(?:حدثن|اخبرن|انبان|ثنا|انا|نا|ابنا|سمعت|قال)\b)"
)

SENTENCE_END_RE = re.compile(
    r"[\.\!\؟»\"':\]﴾]\s*(?:\(\^[٠-٩0-9]{1,2}\)\s*)*[\.\!\؟»\"'\]]?\s*$"
)
ITHAF_NUM_RE = re.compile(r"إتحاف المهرة\s*\([^)]*-\s*([٠-٩0-9]+)\)")

# ---------------------------------------------------------------------------
# 2. Hakim Post-Matn Commentary & Verdict Separation Patterns
# ---------------------------------------------------------------------------

# Full-line Hakim commentary / verdict / bridge openers (on diacritic-stripped, Arabic-mapped text)
HAKIM_COMMENT_LINE_UNVOC_RE = re.compile(
    r"^(?:و\s*)?(?:"
    r"هذا\s+(?:حديث|الحديث|اسناد|الاسناد|موقوف|اثر|قول|خبر|شاهد)\s*(?:،\s*)?(?:مسند|كبير|\[?صحيح\]?|غريب|لم\s+يخرجاه|لم\s+يخرج\s+في\s+الصحيح|تفرد|مفسر|من\s+اصول|عالي|عال|شاذ|منكر|لا\s+اعلم|علي\s+شرط|مصري|شامي|كوفي|بصري|مدني|مكي|اتفقا|مشهور|محفوظ|ثابت|حسن|ضعيف|مرسل|موقوف|فيه\s+فوايد|له\s+طرق|له\s+اصل|تداوله|باسناد\s+صحيح|اسناده\s+صحيح|ايضا\s+صحيح|خرجته|من\s+اوله|مما\s+لا\s+يوهن|قد\s+خرجاه|قد\s+اخرجاه|مخرج|مستقيم|مثل\s+الاول|وصله|رواه|ذكره\s+(?:مسلم|البخاري)|حفظه)|"
    r"هذا\s+(?:باب\s+كبير|صحيح\s+(?:علي\s+شرط|الاسناد|من\s+حديث)|مما\s+لا\s+يوهن|لا\s+يوهن|لا\s+يفسد|التوقيف\s+لا\s+يوهن)|"
    r"(?:ف)?هذه\s+(?:الاحاديث|الاخبار|الاسانيد)\b|"
    r"كلا\s+الاسنادين\s+صحيح|الاسنادان\s+صحيحان|"
    r"صحيح\s+(?:الاسناد|علي\s+شرط|علي\s+رسم|الاسنادين)|"
    r"غريب\s+صحيح\s+الاسناد|موقوف\s+صحيح\s+الاسناد|"
    r"حديث\s+(?:صحيح|كبير|غريب|مشهور|عالي|عال|متواتر|اخر\s+بهذا\s+الاسناد)\b|"
    r"حديث\s+[^\n\.]{2,55}\s+صحيح\s+(?:علي\s+شرط|الاسناد)|"
    r"اسناد(?:ه)?\s+(?:صحيح|علي\s+شرط|غريب|مصري|شامي|كوفي|مدني|مكي|بصري)|"
    r"(?:ف)?قد\s+(?:اتفق|اتفقا|احتج|احتجا|اخرج|اخرجا|اخرجاه|اخرجه|خرجا|خرجه|خرجاه|صح|صحت|ثبت\s+الحديث|اسند\s+هذا\s+الحديث|استشهد|ذكرت|تقدم|روي|روي\s+ايضا|روينا|تاملت|استدركت|اختلف\s+ايمتنا|تفرد)\b|"
    r"انما\s+(?:اتفقا|اخرجا|اخرجه|ذكرته|استشهدت|اوردته|خرجته|صححته)\b|"
    r"قال\s+(?:الحاكم|ابو\s+عبد\s+الله(?:\s+الحافظ)?)\b|"
    r"قال\s*:\s*وانما\s+(?:استشهدت|ذكرته|اخرجته|اوردته)|"
    r"له\s+شاهد|وله\s+شاهد|وللحديث\s+شاهد|وللحديث\s+شواهد|وله\s+شواهد|وشاهده\b|ولهذا\s+الحديث\s+شاهد|لهذا\s+الحديث\s+شاهد|ولهذه\s+الزيادات|وله\s+في\s+سنده|"
    r"وفي\s+الشواهد\b|في\s+الشواهد\b|"
    r"رواه\s+هذا\s+الحديث|رواته\s+ثقات|رجاله\s+ثقات|"
    r"اما\s+حديث\s+[^\n]{2,55}[:،]|واما\s+حديث\s+[^\n]{2,55}[:،]|"
    r"فمنها\s+ما\s*:?$|ومنها\s+ما\s*:?$|احدها\s+ما\s+ذكرناه|ومنهم\s+[^\n:]{2,55}:\s*$|"
    r"وهكذا\s+(?:رواه|قال)\s+[^\n]{2,120}|"
    r"وقد\s+(?:روي\s+(?:عن|ايضا|من|هذا\s+الحديث)|اخرجاه|اخرجه|خرجاه|اتفق|اتفقا|احتج|صح|تقدم|تاملت|تابع|تابعه|شهد|ذكرت|اوردت|رواه)\b|"
    r"لم\s+يخرجاه\b|ولم\s+يخرجاه\b|"
    r"وهذه\s+سنه\s+تداولها|"
    r"تفرد\s+به\s+[^\n]{2,65}(?:وهو\s+ثقه|فان\s+كان\s+محفوظا|صحيح)|"
    r"[ا-ي\s]{2,35}\s+ليس\s+من\s+شرط\s+هذا\s+الكتاب|"
    r"و[ا-ي]{2,15}\s+هذا\s+(?:هو\s+ابن|ثقه|من\s+ثقات|لم\s+يخرجا|شيخ|تابعي|صحابي)|"
    r"بشر\s+بن\s+بكر\s+ثقه|وهشيم\s+وقراد\s+ابو\s+نوح\s+ثقتان|غير\s+ان\s+البصريين\s+من\s+اصحاب|"
    r"والشيخان\s+(?:لم|لا|قد|انما)|"
    r"ذكر\s+المصنف|سمعت\s+ابا\s+علي\s+الحافظ\s+يقول|"
    r"حدثنا\s+ابو\s+العباس\s*،?\s*عن\s+بحر\s+في\s+المسند|"
    r"هذا\s+ابو\s+[^\n]{2,45}$|"
    r"[^\n]{0,500}وانما\s+شرحتها\s+في\s+اخر\s+هذا\s+الكتاب|"
    r"(?:هذا\s+)?اخر\s+كتاب\s+|"
    r"كتاب\s+(?:الجهاد|الطهاره|الصلاه|الزكاه|الصوم|المناسك|البيوع|النكاح|الطلاق|التفسير|الاحكام|الاطعمه|الاشربه|البر|اللباس|الطب|الرقاق|الحدود|الفتن)\s*$)"
)

# Secondary trailing bridge line right before next numbered hadith (ends with ':' announcing next route/shahid)
HAKIM_TRAILING_BRIDGE_UNVOC_RE = re.compile(
    r"^(?:و\s*)?(?:اما\s+حديث|واما\s+حديث|فمنها\s+ما|ومنها\s+ما|ومنهم\s*:?\s*[^\n:]{2,50}|وله\s+شاهد|وشاهده|"
    r"حديث\s+اخر\s+بهذا\s+الاسناد|وقد\s+تابعه|وقد\s+روي|وفي\s+الشواهد|وهذا\s+له\s+شاهد|"
    r"و[^\n]{2,50}\s+سمع\s+هذا\s+الحديث\s+من\s+ابيه\s+ايضا|"
    r"وقد\s+اختلفوا\s+في\s+كنيه|وقد\s+روي\s+ان\s+النبي)[^\n]{0,120}:\s*$"
)

# Inline Hakim verdict / trailing bridge appended on the SAME line after '(^N).' or closing quote/period/comma
INLINE_HAKIM_VERDICT_UNVOC_RE = re.compile(
    r"(?:\(\^[٠-٩0-9]{1,2}\)\s*[\.،؛…]?|[\.\!\؟»\"﴿﴾،,]\s*(?:\(\^[٠-٩0-9]{1,2}\)\s*[\.،؛…]?)?|…\s*(?:\(\^[٠-٩0-9]{1,2}\)\s*)?)\s+"
    r"((?:و\s*)?(?:هذا\s+(?:حديث|الحديث|اسناد|الاسناد)\s+(?:\(\^[0-9]{1,2}\)\s*)?(?:ايضا\s+)?(?:صحيح|غريب|لم\s+يخرجاه|تفرد|موقوف|عالي|عال|مصري|شامي|كوفي|مدني|مكي|بصري|محفوظ|مسند|كبير|من\s+اوله)|"
    r"هذا\s+صحيح\s+(?:\(\^[0-9]{1,2}\)\s*)?(?:علي\s+شرط|الاسناد)|"
    r"هذا\s+لفظ\s+حديث\s+[^\.\n]{2,60}صحيح|"
    r"هذه\s+ام\s+معقل[^\.\n]{2,55}صحيح|"
    r"(?:وهو|هو|فانه|فاذا\s+الحديث)\s+صحيح\s+(?:\(\^[0-9]{1,2}\)\s*)?(?:علي\s+شرط|الاسناد)|"
    r"صحيح\s+(?:\(\^[0-9]{1,2}\)\s*)?(?:الاسناد|علي\s+شرط|علي\s+رسم)|"
    r"حديث\s+(?:[^\n\.]{2,45}\s+)?صحيح\s+(?:\(\^[0-9]{1,2}\)\s*)?(?:الاسناد|علي\s+شرط)|"
    r"هذه\s+الاحاديث\s+كلها\s+صحيحه|"
    r"قد\s+احتج\s+(?:البخاري|مسلم|الشيخان)\b|"
    r"وقد\s+روي\s+(?:هذا\s+الحديث\s+)?باسناد\s+صحيح|"
    r"ولهذا\s+الحديث\s+شواهد|"
    r"قال\s+الحاكم\s*:?\s*(?:هذا|قد|انما|لم|صحيح)|"
    r"منهم\s*:?\s*[^\.\n]{2,85}:\s*$|"
    r"اما\s+حديث\s+[^\.\n]{2,65}:\s*$))"
)

# ---------------------------------------------------------------------------
# 3. Four-Voice Grading Patterns (Hakim x Dhahabi x Ibn Hajar x Dar al-Minhaj)
# ---------------------------------------------------------------------------

# Manuscript-variant & non-critique phrase scrub BEFORE checking weak signals!
# Prevents:
#   1. 'قوله "أبي" ساقط من (د)' / 'ساقط من سائر النسخ' (normalized strips parens -> 'ساقط من د'!)
#   2. 'قوله "مرسل" ساقط من (م)' (quoted manuscript words!)
#   3. 'وضعه ابن حجر في الإتحاف في مسند...' ("placed it in Ithaf under...", NOT "fabricated it"!)
#   4. 'سيأتي في الرقاق (8170) من حديث ... متروك' (a DIFFERENT chain/hadith cross-referenced!)
MANUSCRIPT_DROP_SCRUB_RE = re.compile(
    r"(?:قوله\s+(?:[^\.\n]{1,75}?)\s+(?:اثبتناه\s+من\s+[ا-ي\s]{1,20}\s+وهو\s+)?ساقط(?:ه|ون)?(?:\s+باكمله|\s+كله|\s+منها)?\s+(?:من|عن)\s+(?:(?:[ا-ي]{1,2}\b\s*(?:و|ر)?\s*)+|(?:ساير|جميع|اكثر|بعض)\s+النسخ|النسخ|الاصل|الاصول|المطبوع|التلخيص|الاتحاف|السند|الاسناد)|"
    r"من\s+(?:قوله|اول)?\s*(?:[^\.\n]{1,75}?)\s+الي\s+(?:هاهنا|هنا|ههنا)\s+ساقط(?:ه|ون)?(?:\s+باكمله|\s+كله)?\s+(?:من|عن)\s+(?:(?:[ا-ي]{1,2}\b\s*(?:و|ر)?\s*)+|(?:ساير|جميع|اكثر|بعض)\s+النسخ|النسخ|الاصل|الاصول)|"
    r"(?:الحديث\s+|والحديث\s+|وهو\s+|وهي\s+)?ساقط(?:ه|ون)?(?:\s+باكمله|\s+كله|\s+منها)?\s+(?:من|عن)\s+(?:(?:[ا-ي]{1,2}\b\s*(?:و|ر)?\s*)+|(?:ساير|جميع|اكثر|بعض)\s+النسخ|النسخ|الاصل|الاصول|المطبوع|التلخيص|الاتحاف|السند|الاسناد)|"
    r"سقط(?:ت)?\s+(?:من|في|عن|ذكر)\s+(?:(?:[ا-ي]{1,2}\b\s*(?:و|ر)?\s*)+|النسخ|الاصل|السند|الاتحاف|التلخيص)|"
    r"(?:ف)?بينهما\s+راو\s+ساقط|"
    r"وضعه\s+(?:ابن\s+حجر|الحافظ|المصنف|الذهبي|البخاري|مسلم)?\s*(?:في\s+الاتحاف\s+)?في\s+(?:مسند|كتاب|باب|المستدرك|التلخيص|مناقب|تفسير)|"
    r"(?:سياتي|تقدم|ياتي|سلف)\s+(?:في\s+[ا-ي\s]{2,25}\s*)?(?:برقم\s*)?[0-9]{1,5}\s+من\s+حديث[^\.\n]{1,240}|"
    r"لم\s+يخرج\s+الشيخان\s+حديث\s+[^\.\n]{2,180}(?:متروك|ضعيف|واه|منكر))"
)

# Pure manuscript / lexical / Quranic footnote detectors (NOT grading verdicts!)
PURE_VARIANT_FN_RE = re.compile(
    r"^(?:في\s+\([^)]+\)|في\s+(?:النسخ|جميع\s+النسخ|الاصل|المطبوع|التلخيص|الاتحاف)\s*:|"
    r"كذا\s+في\s+|قوله\s*:|من\s+قوله\s*:|ما\s+بين\s+المعقوفين|سقط\s+من|سقطت\s+من|"
    r"زاد\s+في\s+|زياده\s+من|المثبت\s+من|تصحف\s+في|تحرف\s+في|بياض\s+في|"
    r"\([^\)]+:\s*(?:ايه|الايه)?\s*[0-9]+|سوره\s+)"
)

# Hakim explicit authentication in body commentary
HAKIM_AUTH_NORM_RE = re.compile(
    r"(?:هذا\s+حديث\s+صحيح|صحيح\s+الاسناد|صحيح\s+علي\s+شرط|صحيح\s+علي\s+رسم|"
    r"هذا\s+اسناد\s+(?:(?:مصري|شامي|كوفي|بصري|مدني|مكي)\s+)?صحيح|"
    r"اسناده\s+(?:(?:مصري|شامي|كوفي|بصري|مدني|مكي)\s+)?صحيح|"
    r"حديث\s+صحيح|حديثه\s+صحيح|موقوف\s+صحيح|اسناد\s+صحيح|"
    r"هذه\s+الاحاديث\s+كلها\s+صحيحه|كلها\s+صحيحه|"
    r"علي\s+شرط\s+(?:الشيخين|البخاري|مسلم|احدهما)|"
    r"رواته\s+(?:كلهم\s+)?ثقات|رجاله\s+(?:كلهم\s+)?ثقات|"
    r"قد\s+(?:احتج|احتجا|ثبت\s+الحديث)|احتج\s+به\s+(?:الشيخان|البخاري|مسلم)|"
    r"مستقيم\s+وليس\s+له\s+عله|صحيح\s+من\s+حديث|"
    r"لم\s+يخرجاه|ولم\s+يخرجاه|لم\s+يخرج\s+في\s+الصحيحين)"
)
HAKIM_SHAHID_ONLY_NORM_RE = re.compile(
    r"(?:انما\s+ذكرته\s+شاهدا|ليس\s+من\s+شرط\s+هذا\s+الكتاب|وان\s+لم\s+يكن\s+علي\s+شرط|"
    r"ذكرته\s+تعجبا|اشترطنا\s+اخراج\s+مثله\s+في\s+الشواهد|"
    r"هذا\s+حديث\s+غريب(?!.*صحيح)|غريب\s+الاسناد(?!.*صحيح))"
)

# Verified Sahihayn match in footnotes (with strict refutation & non-Sahih guards!)
SAHIHAYN_REFUTED_RE = re.compile(
    r"(?:نقول\s*:?\s*(?:لم|ولم)\s+يخرج(?:ه|اه)|كذا\s+قال\s+ولم\s+يخرج(?:ه|اه)|"
    r"لم\s+يخرج(?:ه|اه)\s+(?:مسلم|البخاري|الشيخان)\s+(?:بهذا\s+اللفظ|من\s+هذا\s+الوجه)?|"
    r"وهم\s+في\s+عزوه|فلم\s+يخرج\s+(?:البخاري|مسلم)|"
    r"انما\s+اخرجه\s+(?:البخاري|مسلم)\s+في\s+(?:التاريخ|الادب\s+المفرد|خلق\s+افعال|الضعفاء|التمييز))"
)
SAHIHAYN_BOTH_RE = re.compile(
    r"(?:بل\s+اخرجاه\b|وقد\s+خرجاه\b|قد\s+خرجاه\b|وقد\s+اخرجاه\b|قد\s+اخرجاه\b|"
    r"اخرجه\s+الشيخان\b|اخرجاه\s+في\s+الصحيحين|هو\s+في\s+الصحيحين\b|ذا\s+في\s+الصحيحين\b|"
    r"متفق\s+عليه\b|اتفق\s+(?:عليه\s+)?الشيخان\b|"
    r"بل\s+اخرجه\s+البخاري\s*[^\.\n]{0,45}ومسلم\b|"
    r"هو\s+في\s+البخاري\s+ومسلم\b|ذا\s+في\s+البخاري\s+ومسلم\b|"
    r"في\s+البخاري\s+ومسلم\b)"
)
SAHIHAYN_BUKHARI_RE = re.compile(
    r"(?:بل\s+انفرد\s+به\s+البخاري\b|بل\s+(?:قد\s+)?اخرجه\s+البخاري\b(?!\s+في\s+(?:التاريخ|الادب\s+المفرد|خلق|الضعفاء|جزء))|"
    r"(?:ذا|هو|والحديث)\s+في\s+(?:صحيح\s+)?البخاري\b(?!\s+تعليقا)|"
    r"(?:قد|وقد)\s+اخرجه\s+البخاري\b(?!\s*(?:\([^)]+\)\s*)?(?:تعليقا|في\s+(?:التاريخ|الادب\s+المفرد|خلق|الضعفاء|جزء)))|"
    r"قلت\s*:\s*(?:قد\s+)?اخرجه\s+البخاري\b)"
)
SAHIHAYN_MUSLIM_RE = re.compile(
    r"(?:بل\s+انفرد\s+به\s+مسلم\b|بل\s+(?:قد\s+)?اخرجه\s+مسلم\b(?!\s+في\s+التمييز)|"
    r"(?:ذا|هو|والحديث)\s+في\s+(?:صحيح\s+)?مسلم\b|"
    r"(?:قد|وقد)\s+اخرجه\s+مسلم\b(?!\s+في\s+التمييز)|"
    r"قلت\s*:\s*(?:قد\s+)?اخرجه\s+مسلم\b)"
)

# Dhahabi quote extractor from Dar al-Minhaj footnotes
DHAHABI_INTRO_RE = re.compile(
    r"(?:(?:قال|وقال)\s+الذهبي(?:\s+في\s+(?:التلخيص|موضوعات[^\:]{0,35}|الميزان|هنا))?|"
    r"(?:تعقبه|وتعقبه)\s+الذهبي(?:\s+في\s+التلخيص)?|"
    r"في\s+التلخيص)\s*:?\s*(?:[\"«\(]([^\"»\)]{2,500})[\"»\)]|([^\n\.]{4,280}))"
)
DHAHABI_COMMENT_SIGNAL_RE = re.compile(
    r"(?:قال\s+الذهبي|وقال\s+الذهبي|تعقبه\s+الذهبي|وتعقبه\s+الذهبي|"
    r"في\s+التلخيص\s*:\s*[\"«\(]?\s*(?:قلت|ضعيف|صحيح|حسن|موضوع|منكر|واه|ساقط|متروك|مرسل|منقطع|موقوف|باطل|كذا|لم\s+يتكلم|علي\s+شرط|في\s+البخاري|في\s+مسلم|اخرجه|متفق|سكت|ليس|بل\s))"
)

# Severe weakening / fabrication signals (checked AFTER scrubbing MANUSCRIPT_DROP_SCRUB_RE!)
SEVERE_WEAK_RE = re.compile(
    r"(?:\bموضوع\b|\bموضوعه\b|\bباطل\b|\bكذب\b|\bكذاب\b|\bمتهم\b|\bوضاع\b|\bوضعه\b|\bاختلقه\b|\bافتراه\b|"
    r"\bهالك\b|\bمتروك\b|\bتركوه\b|\bتالف\b|\bواه\b|\bواهي\b|\bساقط\b|\bمظلم\b|"
    r"ضعيف\s+جدا|منكر\s+جدا|منكر\s+الحديث|كثير\s+المناكير|ذو\s+مناكير|شبه\s+موضوع|"
    r"لا\s+اصل\s+له|مجمع\s+علي\s+ضعفه|اتفقوا\s+علي\s+ضعفه|لا\s+يحل\s+الاحتجاج|"
    r"اخزي\s+الله\s+من\s+وضعه|اشهد\s+بالله[^\.]{0,25}كذب|كان\s+يضع\s+الحديث|يضع\s+الحديث|"
    r"اني\s+له\s+الصحه|هذا\s+حديث\s+منكر|\bمنكر\b(?:\s+غريب|\s+جدا|\s+الاسناد)?|"
    r"ليس\s+بشيء|لا\s+يكتب\s+حديثه|ذاهب\s+الحديث|مطروح\s+الحديث|"
    r"اسناده\s+واه|سنده\s+واه|سنده\s+مظلم|اسناده\s+مظلم|اسناده\s+تالف|اسناده\s+ساقط)"
)

# Mild / disputable weakening signals
MILD_WEAK_RE = re.compile(
    r"(?:\bضعيف\b|\bضعفوه\b|\bضعفه\b|\bيضعف\b|\bضعف\b(?:\s+في\s+الحديث|\s+الاسناد)?|"
    r"لا\s+يحتج\s+به|ليس\s+بحجه|ليس\s+بقوي|ليس\s+بالقوي|فيه\s+ضعف|فيه\s+لين|فيه\s+نظر|فيه\s+مقال|فيه\s+جهاله|"
    r"لا\s+يصح\b|لم\s+يصح\b|ليس\s+بصحيح|ما\s+هو\s+بصحيح|بل\s+لا\s+يصح|لو\s+صح\b|"
    r"\bمنقطع\b|فيه\s+انقطاع|انقطاع\b|\bمرسل\b|فيه\s+ارسال|\bمعضل\b|\bمعلول\b|\bمعل\b|\bمضطرب\b|\bشاذ\b|"
    r"\bمجهول\b|لا\s+يعرف\b|لا\s+يدري\s+من\s+هو|ليس\s+بالمعروف|غير\s+محفوظ|"
    r"لم\s+يسمع\s+من|لم\s+يدرك\b|لم\s+يلق\b|راو\s+ساقط|ينظر\s+هل\s+سمع|"
    r"وقفه\s+|الصواب\s+وقفه|بل\s+موقوف|بل\s+مرسل|بل\s+منقطع|الموقوف\s+اصح|"
    r"قلت\s*:\s*(?:كذا\s+قال\s*،?\s*)?لا\b|كذا\s+قال\s*،?\s*قلت\s*:\s*لا\b|قلت\s*:\s*كلا\b)"
)

# Condition-only critique (says Bukhari/Muslim didn't cite narrator, NOT that narrator/hadith is weak!)
COND_ONLY_RE = re.compile(
    r"(?:ما\s+احتج|لم\s+يحتج|ولم\s+يحتج|لم\s+يخرج\s+له|ما\s+اخرج\s+له|ليس\s+علي\s+شرط|وليس\s+علي\s+شرط|"
    r"ما\s+هو\s+علي\s+شرط|بل\s+علي\s+شرط|ليس(?:ا|وا)?\s+من\s+رجال(?:ه|هما))"
)

# Dhahabi explicit authentication / improvement inside his quote
DHAHABI_SAHIH_RE = re.compile(
    r"(?:قلت\s*:\s*(?:صحيح|اسناده\s+صحيح|سنده\s+صحيح|سنده\s+جيد|اسناده\s+جيد|سنده\s+قوي|اسناده\s+قوي|"
    r"علي\s+شرط\s+(?:الشيخين|البخاري|مسلم|خ|م)|اما\s+هذا\s+فثابت|ثابت|وهو\s+صحيح|هو\s+صحيح)|"
    r"اسناده\s+صحيح|سنده\s+صحيح|سنده\s+جيد|اسناده\s+جيد|اسناده\s+قوي|سنده\s+قوي|رجاله\s+ثقات(?!.*(?:انقطاع|منقطع|مرسل|ضعيف|واه|منكر)))"
)
DHAHABI_HASAN_RE = re.compile(
    r"(?:قلت\s*:\s*(?:حسن|بل\s+هو\s+حسن|اسناده\s+حسن|سنده\s+حسن|اسناده\s+صالح|سنده\s+صالح|صالح|لا\s+باس\s+به)|"
    r"بل\s+هو\s+حسن|واسناده\s+صالح|وسنده\s+صالح|واسناده\s+حسن|حديث\s+حسن|اسناده\s+حسن|اسناده\s+صالح)"
)

# Non-Hakim authenticators / corroborators quoted inside footnotes (e.g. #911, #1401, #3925, #4200, #1051)
NON_HAKIM_AUTH_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ابن حبان",
        re.compile(
            r"(?:صححه[^\.]{0,40}ابن\s+حبان|صحح[^\.]{0,40}ابن\s+حبان|"
            r"وثقه\s+ابن\s+حبان[^\.]{0,55}(?:وصحح|صحح)|"
            r"(?:هو|اخرجه|رواه)\s+(?:في\s+)?(?:صحيح\s+)?ابن\s+حبان\b(?!\s+في\s+(?:المجروحين|الضعفاء))|"
            r"(?:اخرجه|رواه)[^\.]{0,45}وابن\s+حبان\b)"
        ),
    ),
    (
        "ابن خزيمة",
        re.compile(
            r"(?:صححه[^\.]{0,40}ابن\s+خزيمه|وابن\s+خزيمه[^\.]{0,40}(?:صحح|له\s+هذا\s+الحديث)|"
            r"(?:هو|اخرجه|رواه)\s+(?:في\s+)?(?:صحيح\s+)?ابن\s+خزيمه\b|"
            r"(?:اخرجه|رواه)[^\.]{0,45}وابن\s+خزيمه\b)"
        ),
    ),
    (
        "الترمذي",
        re.compile(
            r"(?:(?:قال|وقال)\s+الترمذي[^\.]{0,75}(?:حديث\s+حسن|حديث\s+صحيح|حسن\s+صحيح|حسن\s+غريب)|"
            r"(?:صححه|حسنه)\s+الترمذي)"
        ),
    ),
    (
        "ابن حجر",
        re.compile(
            r"(?:(?:قال|وقال)\s+(?:ابن\s+حجر|الحافظ)[^\.]{0,65}(?:اسناده\s+صحيح|اسناده\s+حسن|حديث\s+حسن|حديث\s+صحيح|رجاله\s+ثقات(?!.*(?:انقطاع|منقطع|مرسل|ضعيف))|لا\s+باس\s+به|اسناده\s+قوي)|"
            r"(?:صححه|حسنه|جوده|قواه)\s+(?:ابن\s+حجر|الحافظ))"
        ),
    ),
    (
        "الذهبي",
        re.compile(r"(?:لكن\s+تابعه\s+عليه\s+غيره|بل\s+هو\s+حسن|واسناده\s+صالح|واسناده\s+حسن|اسناده\s+جيد|سنده\s+جيد)"),
    ),
    (
        "الضياء المقدسي",
        re.compile(r"(?:اخرجه\s+الضياء\s+في\s+المختاره|في\s+المختاره|صححه\s+الضياء)"),
    ),
    (
        "النووي",
        re.compile(r"(?:(?:صححه|حسنه|جوده)\s+النووي|قال\s+النووي[^\.]{0,40}(?:صحيح|حسن))"),
    ),
    (
        "أحمد بن حنبل",
        re.compile(r"(?:صححه\s+احمد|قواه\s+احمد|قال\s+احمد[^\.]{0,35}(?:صحيح|حسن|جيد))"),
    ),
    (
        "البوصيري",
        re.compile(r"(?:(?:صححه|حسنه)\s+البوصيري|قال\s+البوصيري[^\.]{0,40}(?:اسناده\s+صحيح|اسناده\s+حسن|رجاله\s+ثقات))"),
    ),
    (
        "الهيثمي",
        re.compile(r"(?:قال\s+الهيثمي[^\.]{0,45}(?:رجاله\s+رجال\s+الصحيح|رجاله\s+ثقات|اسناده\s+حسن|اسناده\s+جيد))"),
    ),
    (
        "ابن كثير",
        re.compile(r"(?:(?:صححه|حسنه|جوده)\s+ابن\s+كثير|قال\s+ابن\s+كثير[^\.]{0,40}(?:اسناده\s+جيد|اسناده\s+صحيح|اسناده\s+حسن))"),
    ),
)

# Named weakeners extracted from footnotes (capped to max 3!)
WEAKENER_NAME_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("الذهبي", re.compile(r"(?:قال\s+الذهبي|وقال\s+الذهبي|تعقبه\s+الذهبي|في\s+التلخيص)")),
    ("ابن حجر", re.compile(r"(?:قال\s+(?:ابن\s+حجر|الحافظ)|في\s+الاتحاف\s*:?\s*\"?\s*قلت|في\s+اللسان|في\s+التقريب|في\s+التهذيب)")),
    ("أبو حاتم", re.compile(r"(?:قال\s+ابو\s+حاتم|عن\s+ابيه|قاله\s+ابو\s+حاتم|ضعفه\s+ابو\s+حاتم)")),
    ("البخاري", re.compile(r"(?:قال\s+البخاري|ضعفه\s+البخاري|في\s+تاريخه)")),
    ("الدارقطني", re.compile(r"(?:قال\s+الدارقطني|ضعفه\s+الدارقطني|جزم[^\.]{0,20}الدارقطني)")),
    ("النسائي", re.compile(r"(?:قال\s+النسايي|ضعفه\s+النسايي)")),
    ("ابن معين", re.compile(r"(?:قال\s+ابن\s+معين|ضعفه\s+ابن\s+معين)")),
    ("أحمد بن حنبل", re.compile(r"(?:قال\s+احمد|ضعفه\s+احمد|انكره\s+احمد)")),
    ("ابن عدي", re.compile(r"(?:قال\s+ابن\s+عدي|ضعفه\s+ابن\s+عدي)")),
    ("العقيلي", re.compile(r"(?:قال\s+العقيلي|ضعفه\s+العقيلي)")),
    ("البيهقي", re.compile(r"(?:قال\s+البيهقي|ضعفه\s+البيهقي)")),
    ("ابن المديني", re.compile(r"(?:قال\s+ابن\s+المديني|ضعفه\s+ابن\s+المديني)")),
    ("أبو زرعة", re.compile(r"(?:قال\s+ابو\s+زرعه|ضعفه\s+ابو\s+زرعه)")),
    ("العراقي", re.compile(r"(?:قال\s+العراقي|تعقبه\s+العراقي)")),
    ("ابن الملقن", re.compile(r"(?:قال\s+ابن\s+الملقن)")),
    ("ابن الجوزي", re.compile(r"(?:ابن\s+الجوزي)")),
    ("دار المنهاج", re.compile(r"(?:\bنقول\s*:|^هو\s*:|^يعني\s*:|من\s+رجال\s+التهذيب)")),
)

# ---------------------------------------------------------------------------
# 4. Isnad Stripping, Ref-Only Folding & Narration Type Patterns
# ---------------------------------------------------------------------------

# Pre-Matn isnad chain opener (including Mustadrak variants, ellipsis lacunae, & OCR typos)
ISNAD_CHAIN_START_UNVOC_RE = re.compile(
    r"^(?:[\.\u2026\s\[\(]*"
    r"(?:(?:و|ف|كما\s+|فقد\s+|وقد\s+|ما\s+|فيما\s+)?(?:حدثن[اي]ه?|اخبرن[اي]ه?|انبان[اي]ه?|حدثتني|اخبرتني|"
    r"اخيرنا|احبرنا|خبرني|اخرجنا|ثنا|ثني|انا(?!\s+ابو\s+طلحه\b)|ابنا|نا|نبا|سمعت|قرات|كتب\s+الي|وباسناده|وبه|وبهذا\s+الاسناد)\b|"
    r"قال\s+(?:ابن\s+اسحاق|محمد\s+بن\s+عمر|ابو\s+العباس|ابو\s+بكر|ابو\s+علي|ابو\s+عبد\s+الله|سفيان|عبد\s+الرحيم|اسماعيل|ابن\s+عمر|ابن\s+وهب|موسي\s+بن\s+جبير|الزهري|شعبه|مالك|الواقدي|الزبير|مصعب)\s*:?\s*(?:و|ف)?(?:حدثن|اخبرن|سمعت|ثنا|انا|عن)|"
    r"ابو\s+العباس\s+محمد\s+بن\s+يعقوب[،,\s]+(?:ثنا|انا|اخبرن|حدثن)|"
    r"[\.\u2026]{3,}\s*[\[\s]*[ا-ي]))"
)

# Line is a pure pre-Matn converging isnad (no Matn quote/speech yet!)
PURE_PRE_MATN_ISNAD_LINE_UNVOC_RE = re.compile(
    r"^(?:و|ف)?(?:اخبرن[اي]ه?|حدثن[اي]ه?|انبان[اي]ه?|ثنا|انا|نا|ابنا|"
    r"قال\s+(?:محمد\s+بن\s+عمر|ابن\s+اسحاق|ابو\s+بكر|ابو\s+العباس)\s*:?\s*(?:و|ف)?(?:حدثن|اخبرن))\b"
)

# Strict transmission verbs for scanning chain end (NO bare 'انا' pronoun!)
CHAIN_CONNECTOR_UNVOC_RE = re.compile(
    r"(?:^|[\s،,:؛\-])(?:و\s*|ف\s*)?"
    r"(?:حدثن[اي]ه?|حدثكم|حدثهم|حدثتني|اخبرن[اي]ه?|اخبرتني|انبان[اي]ه?|اخيرنا|احبرنا|خبرني|اخرجنا|"
    r"ثنا|ثني|ابنا|نبا|ع[ن]\s+|عن\s+)(?:\s|$)"
)
# Also handle 'أَنَا' (abbreviated أخبرنا) ONLY when preceded by comma/colon/start and NOT 'ما أنا / أنا الذي / قال أنا'
ABBREV_ANA_UNVOC_RE = re.compile(r"(?:^|[،,:\.]\s*)انا\s+(?=(?:ابو|ابي|ابن|عبد|محمد|احمد|علي|عمر|عثمان|ابراهيم|اسماعيل|اسحاق|يحيي|يزيد|سفيان|شعبه|مالك|الربيع|هشام|هشيم|وكيع|جرير|حماد|معمر|يونس|سعيد|سليمان|خالد|داود|الحسن|الحسين|الفضل|عبد\s+الله|الليث|الوليد|القاسم|العلاء|منصور|مسعر|اسراييل|شريك|زهير|عاصم|عمرو|عيسي|موسي|بشر|بكر|جعفر|حفص|زيد|سالم|سهل|صالح|طلحه|عباد|عبيد|عتاب|عطاء|عقبه|عماره|عون|عياض|فليح|قتاده|قيس|كثير|معاويه|مغيره|نافع|وهب))")

# Ref-only short stubs (folded backward into preceding hadith's internal_takhrij)
REF_ONLY_STUB_UNVOC_RE = re.compile(
    r"(?:(?:^|[\s،,])(?:بمثله|مثله(?:\s+سواء)?|نحوه(?:\s+سواء)?|بنحوه|بمعناه|بطوله|مطولا|"
    r"فذكر\s+(?:الحديث|نحوه|مثله|بنحوه|بمثله|هذا\s+الحديث|بطوله|باسناده|مثل\s+حديث\s+\S+(?:\s+\S+)?|نحو\s+حديث\s+\S+(?:\s+\S+)?)(?:[،,]?\s+(?:بطوله|سواء|موقوفا|مرسلا|مختصرا|بمعناه|عن\s+[^\.\n]{2,45}|من\s+قول\s+[^\.\n]{2,45}))*|"
    r"فذكره(?:[،,]?\s+(?:باسناده|بنحوه|بمثله|بمعناه|نحوه|مثله|بطوله|مطولا|بتمامه|موقوفا|مرسلا|مرفوعا|عن\s+[^\.\n]{2,45}|من\s+قول\s+[^\.\n]{2,45}))*|"
    r"بهذا\s+الاسناد(?:\s+مثله|\s+نحوه|\s+بمثله|\s+سواء)?(?:[،,]\s*غير\s+انه\s+قال\s*:\s*عن\s+[^\.\n]{2,35})?|"
    r"باسناده(?:\s+مثله|\s+نحوه|\s+ومعناه|\s+ونحوه|\s+سواء)?|"
    r"بهذا\s+الحديث(?:\s+بمعناه)?|"
    r"نحو\s+حديث\s+\S+(?:\s+\S+)?(?:\s+ولم\s+يشك\s+فيه\s+\S+)?|"
    r"مثل\s+حديث\s+\S+(?:\s+\S+)?|"
    r"به(?:\s+سواء)?|"
    r"وانما\s+هو\s+[^\.\n]{2,45})|\.{5,})\s*[\.\؟\!]*\s*$"
)
ZIYADAH_GUARD_UNVOC_RE = re.compile(
    r"(?:وزاد|زاد\s+فيه|الا\s+انه|غير\s+انه(?!\s+قال\s*:\s*عن\s+[^\.\n]{2,35}\.?$)|وقال\s+فيه|وفيه\s*:|ولفظه|بلفظ)"
)
# Pure bare chain-only entry with ZERO Matn (e.g. #265/#302 shared-Matn lead-in, #8447..#8458 mutaba'at, #4963/#5643/#7096)
BARE_LEADIN_TAIL_UNVOC_RE = re.compile(
    r"(?:قَالَا|قالا|قَالُوا|قالوا)\s*:\s*(?:ثنا|حدثنا|اخبرنا|انا)\s+[^\.\n]{2,45}[\.]?\s*$"
)
PURE_CHAIN_NO_MATN_UNVOC_RE = re.compile(
    r"^(?:حدثن[اي]\s+(?:بجميع\s+ما\s+ذكرته|بذكر\s+هذا\s+النسب|بصحه\s+هذا\s+النسب)|"
    r"(?:و|ف)?(?:حدثن[اي]ه?|اخبرن[اي]ه?|انبان[اي]ه?|ثنا|انا)\s+[^\.\"\n«﴿]{5,480}?(?:عن|ثنا|حدثنا|اخبرنا)\s+[^\.\"\n«﴿:]{2,45}\.?\s*$)"
)

# Narration type patterns
PROPHET_ANCHOR_NORM_RE = re.compile(
    r"(?:رسول\s+الله|النبي|صلي\s+الله\s+عليه\s+وسلم|نبي\s+الله|يرفعه|خاتم\s+النبيين)"
)
BIO_PROPHET_ONLY_RE = re.compile(
    r"(?:عمه\s+رسول\s+الله|عم\s+رسول\s+الله|اخت\s+رسول\s+الله|زوج\s+(?:النبي|رسول\s+الله)|"
    r"مولي\s+رسول\s+الله|صاحب\s+رسول\s+الله|صاحب\s+سر\s+رسول\s+الله|كاتب\s+رسول\s+الله|"
    r"موذن\s+رسول\s+الله|شهد\s+بدرا[^\.]{0,40}مع\s+رسول\s+الله|في\s+حياه\s+رسول\s+الله|"
    r"في\s+عهد\s+رسول\s+الله|بعد\s+(?:وفاه|موت)\s+(?:النبي|رسول\s+الله)|قبل\s+وفاه\s+رسول\s+الله|"
    r"توفي\s+رسول\s+الله|قبض\s+رسول\s+الله|هجر(?:ه|ت)\s+رسول\s+الله|مقدم\s+رسول\s+الله)"
)
PROPHET_ACTIVE_SPEECH_RE = re.compile(
    r"(?:(?:قال|فقال|يقول|امر|نهي|صلي|خطب|قضي|بعث|توضا|مسح|قرا|سجد|دعا|صام|حج|طاف|ذبح|لعن|حرم|احل|فرض|سن|ارانا|علمنا|اخبرنا|حدثنا|سيل|اتاه|جاءه|دخل|خرج|كان|لم\s+يكن)\s+(?:رسول\s+الله|النبي|نبي\s+الله)|"
    r"(?:رسول\s+الله|النبي|نبي\s+الله)\s+(?:صلي\s+الله\s+عليه\s+وسلم\s+)?(?:قال|فقال|يقول|امر|نهي|صلي|خطب|قضي|بعث|توضا|مسح|قرا|سجد|دعا|صام|حج|طاف|ذبح|لعن|حرم|احل|كان|سيل|دخل|خرج|اخذ|اعطي|ضرب|رفع|وضع|مس|نظر|التفت|تبسم|ضحك|بكي|غضب|سكت|اذن|رخص)|"
    r"(?:سمعت|رايت|سالت|اتيت|صحبت|شهدت|خدمت)\s+(?:رسول\s+الله|النبي)|"
    r"(?:ان|عن)\s+(?:رسول\s+الله|النبي)\s+(?:صلي\s+الله\s+عليه\s+وسلم)?|"
    r"يا\s+(?:رسول\s+الله|نبي\s+الله)|يرفعه\b)"
)
QUDSI_UNVOC_RE = re.compile(
    r"(?:يرويه\s+عن\s+ربه|فيما\s+يروي(?:ه)?\s+عن\s+(?:الله|ربه)|"
    r"(?<!كما\s)(?<!قد\s)(?<!فقد\s)(?<!اذ\s)(?<!حيث\s)(?<!الذي\s)(?<!لما\s)"
    r"(?:قال|يقول)\s+الله\s+(?:تعالي|عز\s+وجل|تبارك\s+وتعالي|سبحانه\s+وتعالي)"
    r"(?!\s*(?:في\s+[^\n﴿_]{1,35})?[:،«\"\-–—\s]*(?:﴿|__QURAN__))|"
    r"(?<!ماذا\s)(?:قال|يقول)\s+ربكم\b(?!\s*[؟\?]))"
)

BIO_HISTORIANS_NORM_RE = re.compile(
    r"^(?:محمد\s+بن\s+عمر|الواقدي|محمد\s+بن\s+اسحاق|ابن\s+اسحاق|مصعب(?:\s+بن\s+عبد\s+الله)?\s+الزبيري|"
    r"الزبير\s+بن\s+بكار|خليفه\s+بن\s+خياط|محمد\s+بن\s+سعد|ابن\s+سعد|موسي\s+بن\s+عقبه|"
    r"المدايني|ابو\s+معشر|سيف\s+بن\s+عمر|عروه\s+بن\s+الزبير|ابن\s+شهاب|الزهري|ابو\s+عبيده|"
    r"شعيب\s+بن\s+ابراهيم|علي\s+بن\s+محمد\s+المدايني|احمد\s+بن\s+حنبل|يحيي\s+بن\s+معين|"
    r"محمد\s+بن\s+اسماعيل\s+البخاري|ابو\s+بكر\s+بن\s+ابي\s+شيبه|ابو\s+زرعه|ابو\s+حاتم|"
    r"قتاده|مجاهد|عكرمه|سعيد\s+بن\s+جبير|سعيد\s+بن\s+المسيب|الشعبي|ابراهيم\s+النخعي|الحسن|"
    r"عطاء|طاوس|مكحول|السدي|الضحاك|الكلبي|مقاتل|كعب(?:\s+الاحبار)?|وهب\s+بن\s+منبه|"
    r"مالك|الشافعي|سفيان|الاوزاعي|شريح|مسروق|علقمه|الاسود|ابن\s+سيرين|عمرو\s+بن\s+دينار|"
    r"نافع|سالم|عمر\s+بن\s+عبد\s+العزيز|ايوب|يونس|شعبه|وكيع|ابن\s+المبارك|معمر|الحاكم)\b"
)

NON_SAHABI_NAMES_RE = re.compile(
    r"^(?:النبي|رسول\s+الله|نبي\s+الله|الله|ربه|حديث|باب|كتاب|قوله|قول\s+الله|الناس|رجلين|شيء|ان|لا|ما)$"
)


# ---------------------------------------------------------------------------
# 5. Helper Structures & Pure Functions
# ---------------------------------------------------------------------------

@dataclass
class _ParaLine:
    text: str
    page_refs: list[tuple[int, int]] = field(default_factory=list)
    start_page_idx: int = 0
    end_page_idx: int = 0


@dataclass(slots=True)
class MustadrakVerdict:
    grade_tier: GradeTier
    grade_authenticated_by: str = ""
    grade_weakened_list: list[str] = field(default_factory=list)
    grade_note_ar: str = ""
    drop_reason: str = ""
    sahihayn_tag: str = ""  # '[في الصحيحين]', '[في البخاري]', '[في مسلم]', or ''
    is_mawquf_hint: bool = False
    is_hakim_explicit: bool = False
    raw_footnote: str = ""


def _map_clean_pos_to_orig(orig: str, target_clean_idx: int, *, include_diac: bool = False) -> int:
    clean_pos = 0
    i = 0
    n = len(orig)
    while i < n and clean_pos < target_clean_idx:
        if not DIACRITICS_RE.match(orig[i]):
            clean_pos += 1
        i += 1
    if include_diac:
        while i < n and DIACRITICS_RE.match(orig[i]):
            i += 1
    return i


def _strip_caret_markers(text: str) -> str:
    """Remove Dar al-Minhaj (^N) superscript markers cleanly while protecting ﴿...﴾ verse numbers."""
    out = re.sub(r"[ \t]*\(\^[٠-٩0-9]{1,2}\)", "", text)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r" +([،,:؛\.\!\؟»\"])", r"\1", out)
    return out.strip()


def clean_mustadrak_text(text: str) -> str:
    """Clean Dar al-Minhaj markup, entities, caret markers, and orphaned diacritics."""
    if not text:
        return ""
    s = html.unescape(text)
    s = TITLE_SPAN_FULL_RE.sub("", s)
    s = _strip_caret_markers(s)
    s = clean_raw_markup(s, preserve_newlines=True)
    # Remove any stray leading combining diacritics at line start
    cleaned_lines = []
    for ln in s.splitlines():
        ln2 = re.sub(r"^[\u0610-\u061A\u064B-\u065F\u0670]+", "", ln).strip()
        if ln2 and not STAR_SEP_LINE_RE.match(ln2) and ln2 != "﷽":
            cleaned_lines.append(ln2)
    return "\n".join(cleaned_lines).strip()


def stitch_mustadrak_footnotes(
    pages_footnotes: list[tuple[int, str]],
) -> dict[tuple[int, int], str]:
    """Stitch Dar al-Minhaj (^N) footnotes across pages (100% exact match with '=' continuations)."""
    fn_map: dict[tuple[int, int], str] = {}
    last_key: tuple[int, int] | None = None
    for page_idx, fn_raw in pages_footnotes:
        f_s = fn_raw.strip()
        if not f_s:
            continue
        matches = list(FN_CARET_START_RE.finditer(f_s))
        if not matches:
            cont = re.sub(r"^[\s=]+", "", f_s).strip()
            cont = re.sub(r"[\s=]+$", "", cont).strip()
            if cont and last_key is not None:
                fn_map[last_key] = f"{fn_map[last_key]}\n{cont}"
            continue
        prefix = f_s[: matches[0].start()].strip()
        if prefix and last_key is not None:
            cont = re.sub(r"^[\s=]+", "", prefix).strip()
            cont = re.sub(r"[\s=]+$", "", cont).strip()
            if cont:
                fn_map[last_key] = f"{fn_map[last_key]}\n{cont}"
        for i, m in enumerate(matches):
            m_num = int(m.group(1).translate(ARABIC_CHAR_MAP))
            end = matches[i + 1].start() if i + 1 < len(matches) else len(f_s)
            chunk = f_s[m.end() : end].strip()
            chunk = re.sub(r"^[\s=]+", "", chunk).strip()
            chunk = re.sub(r"[\s=]+$", "", chunk).strip()
            key = (page_idx, m_num)
            if key in fn_map:
                fn_map[key] = f"{fn_map[key]}\n{chunk}"
            else:
                fn_map[key] = chunk
            last_key = key
    return fn_map


def _extract_refs_from_line(
    line_text: str, page_idx: int, fn_map: dict[tuple[int, int], str]
) -> list[tuple[int, int]]:
    refs: list[tuple[int, int]] = []
    for m in BODY_CARET_MARKER_RE.finditer(line_text):
        n = int(m.group(1).translate(ARABIC_CHAR_MAP))
        k = (page_idx, n)
        if k in fn_map and k not in refs:
            refs.append(k)
    return refs


def _merge_wrapped_lines(
    line_records: list[tuple[int, str]],
    fn_map: dict[tuple[int, int], str],
) -> list[_ParaLine]:
    """Rejoin cross-page mid-sentence wrapped lines while preserving exact (page, marker) refs."""
    paras: list[_ParaLine] = []
    for p_idx, ln in line_records:
        refs = _extract_refs_from_line(ln, p_idx, fn_map)
        if paras and p_idx > paras[-1].end_page_idx:
            prev = paras[-1]
            prev_t = prev.text.strip()
            cur_unvoc = strip_diacritics(_strip_caret_markers(ln)).translate(ARABIC_CHAR_MAP).strip()
            if (
                prev_t
                and not SENTENCE_END_RE.search(prev_t)
                and not HAKIM_COMMENT_LINE_UNVOC_RE.match(cur_unvoc)
                and not HAKIM_IMLA_HEADER_UNVOC_RE.match(cur_unvoc)
                and not PURE_PRE_MATN_ISNAD_LINE_UNVOC_RE.match(cur_unvoc)
            ):
                prev.text = f"{prev_t} {ln.strip()}"
                prev.end_page_idx = p_idx
                for r in refs:
                    if r not in prev.page_refs:
                        prev.page_refs.append(r)
                continue
        paras.append(
            _ParaLine(text=ln, page_refs=list(refs), start_page_idx=p_idx, end_page_idx=p_idx)
        )
    return paras


def separate_hakim_commentary(
    paras: list[_ParaLine],
    fn_map: dict[tuple[int, int], str],
) -> tuple[list[_ParaLine], list[_ParaLine]]:
    """Split logical paragraphs into (body_paras, hakim_commentary_paras).

    Handles:
      1. Trailing Hakim dictation session headers ('حدثنا الحاكم ... إملاءً').
      2. Full-line Hakim verdicts, commentary, shawahid intros, and Kitab colophons.
      3. Inline trailing Hakim verdicts on the SAME line right after '(^N).' or quote-end.
    """
    if not paras:
        return [], []

    # Step 1: Drop any trailing Hakim dictation session header or Kitab end colophon at end of block
    working = list(paras)
    while len(working) > 1:
        tail_unvoc = strip_diacritics(_strip_caret_markers(working[-1].text)).translate(ARABIC_CHAR_MAP).strip()
        tail_norm = normalize_ar(tail_unvoc)
        if HAKIM_IMLA_HEADER_UNVOC_RE.match(tail_unvoc) or KITAB_END_COLOPHON_RE.match(tail_norm):
            working.pop()
        else:
            break

    # Step 2: Top-down scan for full-line Hakim commentary / verdict boundary (never split idx=0 unless inline)
    for idx, para in enumerate(working):
        unvoc = strip_diacritics(_strip_caret_markers(para.text)).translate(ARABIC_CHAR_MAP).strip()
        if idx > 0:
            if (
                HAKIM_COMMENT_LINE_UNVOC_RE.match(unvoc)
                or HAKIM_TRAILING_BRIDGE_UNVOC_RE.match(unvoc)
                or KITAB_END_COLOPHON_RE.match(normalize_ar(unvoc))
            ):
                before_text = "\n".join(_strip_caret_markers(p.text) for p in working[:idx])
                if len(normalize_ar(before_text).split()) >= 3:
                    return working[:idx], working[idx:]

        # Check inline Hakim verdict appended at tail of this paragraph
        raw_unvoc = strip_diacritics(para.text).translate(ARABIC_CHAR_MAP)
        m_inl = INLINE_HAKIM_VERDICT_UNVOC_RE.search(raw_unvoc)
        if m_inl:
            orig_cut = _map_clean_pos_to_orig(para.text, m_inl.start(1))
            before_part = para.text[:orig_cut].rstrip(" \t-ـ")
            after_part = para.text[orig_cut:].strip()
            before_words = len(
                normalize_ar(
                    "\n".join(
                        [_strip_caret_markers(p.text) for p in working[:idx]]
                        + ([_strip_caret_markers(before_part)] if before_part else [])
                    )
                ).split()
            )
            if before_words >= 3:
                before_refs = _extract_refs_from_line(before_part, para.start_page_idx, fn_map)
                if para.end_page_idx != para.start_page_idx:
                    before_refs.extend(
                        r for r in _extract_refs_from_line(before_part, para.end_page_idx, fn_map) if r not in before_refs
                    )
                after_refs = [r for r in para.page_refs if r not in before_refs]
                body_out = working[:idx] + (
                    [
                        _ParaLine(
                            text=before_part,
                            page_refs=before_refs,
                            start_page_idx=para.start_page_idx,
                            end_page_idx=para.end_page_idx,
                        )
                    ]
                    if before_part
                    else []
                )
                comm_out = [
                    _ParaLine(
                        text=after_part,
                        page_refs=after_refs,
                        start_page_idx=para.end_page_idx,
                        end_page_idx=para.end_page_idx,
                    )
                ] + working[idx + 1 :]
                return body_out, comm_out

    return working, []


# ---------------------------------------------------------------------------
# 6. Four-Voice Grading Reconciliation Engine
# ---------------------------------------------------------------------------

def _extract_named_scholars(
    norm_text: str, patterns: tuple[tuple[str, re.Pattern[str]], ...]
) -> list[str]:
    found: list[str] = []
    for name, rx in patterns:
        if rx.search(norm_text) and name not in found:
            found.append(name)
    return found


def _is_pure_manuscript_or_quran_fn(fn_text: str) -> bool:
    t = clean_raw_markup(fn_text, preserve_newlines=False).strip()
    if not t:
        return True
    tn = normalize_ar(t)
    # Must NOT have any grading/critique/Sahihayn keywords to be dismissed as pure variant
    if re.search(
        r"(?:قال الذهبي|تعقبه|التلخيص\s*:\s*\"?\s*قلت|قال ابن حجر|نقول\s*:|بل اخرجاه|بل انفرد|بل اخرجه|"
        r"موضوع|باطل|كذب|كذاب|متروك|تركوه|واه|تالف|هالك|منكر|ضعيف|ضعفوه|ضعفه|مجهول|منقطع|مرسل|"
        r"اسناده صحيح|اسناده حسن|سنده جيد|سنده صالح|صححه|حسنه|لم يحتج|مجمع علي)",
        tn,
    ):
        return False
    return bool(PURE_VARIANT_FN_RE.match(strip_diacritics(t).translate(ARABIC_CHAR_MAP)))


def classify_mustadrak_verdict(
    *,
    hakim_commentary: str,
    footnotes: list[str],
    inherited_hakim_auth: bool = False,
    inherited_hakim_note: str = "",
) -> MustadrakVerdict:
    """Reconcile Hakim's inline judgment with Dhahabi's Talkhis, Ibn Hajar's Ithaf, and Dar al-Minhaj footnotes."""
    hakim_clean = clean_mustadrak_text(hakim_commentary)
    hakim_norm = normalize_ar(hakim_clean)

    # 1. Evaluate Hakim's own body verdict
    hakim_explicit_auth = bool(HAKIM_AUTH_NORM_RE.search(hakim_norm))
    hakim_shahid_only = (not hakim_explicit_auth) and bool(HAKIM_SHAHID_ONLY_NORM_RE.search(hakim_norm))
    hakim_effective_auth = hakim_explicit_auth or (inherited_hakim_auth and not hakim_shahid_only)

    # 2. Scan all footnotes across the 4 voices
    in_bukhari = False
    in_muslim = False
    dh_severe = False
    dh_mild = False
    dh_sahih = False
    dh_hasan = False
    dh_cond_only = False
    dh_reason = ""
    dh_snippet = ""

    other_severe = False
    other_mild = False
    other_cond_only = False
    other_reason = ""
    other_snippet = ""

    non_hakim_auths: list[str] = []
    weakeners: list[str] = []
    is_mawquf_hint = bool(re.search(r"\b(?:موقوف صحيح|هذا موقوف|موقوفا)\b", hakim_norm))

    relevant_fn_snippets: list[str] = []

    for raw_fn in footnotes:
        fn_clean = clean_raw_markup(raw_fn, preserve_newlines=False).strip()
        if not fn_clean or _is_pure_manuscript_or_quran_fn(fn_clean):
            continue
        fn_norm = normalize_ar(fn_clean)
        # Scrub manuscript-drop phrases ('ساقط من النسخ / ساقط من (و)') BEFORE any weak regex!
        fn_scrubbed = MANUSCRIPT_DROP_SCRUB_RE.sub(" ", fn_norm)

        # A. Verified Sahihayn check (guarded against editorial refutations!)
        if not SAHIHAYN_REFUTED_RE.search(fn_scrubbed):
            if SAHIHAYN_BOTH_RE.search(fn_scrubbed):
                in_bukhari = True
                in_muslim = True
                relevant_fn_snippets.append(fn_clean[:180])
            else:
                if SAHIHAYN_BUKHARI_RE.search(fn_scrubbed):
                    in_bukhari = True
                    relevant_fn_snippets.append(fn_clean[:180])
                if SAHIHAYN_MUSLIM_RE.search(fn_scrubbed):
                    in_muslim = True
                    relevant_fn_snippets.append(fn_clean[:180])

        # B. Non-Hakim authenticators (Ibn Hibban, Ibn Khuzaymah, Tirmidhi, Ibn Hajar, Dhahabi...)
        for auth_name in _extract_named_scholars(fn_scrubbed, NON_HAKIM_AUTH_PATTERNS):
            if auth_name not in non_hakim_auths:
                non_hakim_auths.append(auth_name)

        # C. Dhahabi Talkhis / Mawdu'at critique
        if DHAHABI_COMMENT_SIGNAL_RE.search(fn_scrubbed):
            # Isolate Dhahabi's quote if present, plus keep full footnote for any editor follow-up
            m_dh = DHAHABI_INTRO_RE.search(strip_diacritics(fn_clean).translate(ARABIC_CHAR_MAP))
            dh_q_raw = (m_dh.group(1) or m_dh.group(2) or fn_clean) if m_dh else fn_clean
            dh_q = MANUSCRIPT_DROP_SCRUB_RE.sub(" ", normalize_ar(dh_q_raw))
            if not dh_snippet:
                dh_snippet = fn_clean[:200]
            relevant_fn_snippets.append(fn_clean[:180])

            # Check if Dhahabi says 'وقفه' / 'موقوف'
            if re.search(r"(?:وقفه|بل موقوف|موقوف|الصواب وقفه)", dh_q):
                is_mawquf_hint = True

            # Check severe -> mild -> auth -> cond_only inside Dhahabi's quote
            m_sev = SEVERE_WEAK_RE.search(dh_q)
            if m_sev and not re.search(r"لكن\s+تابعه\s+عليه\s+غيره", dh_q):
                dh_severe = True
                dh_reason = f"dhahabi_severe:{m_sev.group(0)}"
                if "الذهبي" not in weakeners:
                    weakeners.append("الذهبي")
            elif m_sev and re.search(r"لكن\s+تابعه\s+عليه\s+غيره", dh_q):
                # Dhahabi weakened the chain ('واه') but noted corroborating mutaba'ah -> mild/mukhtalaf!
                dh_mild = True
                if "الذهبي" not in weakeners:
                    weakeners.append("الذهبي")
            elif MILD_WEAK_RE.search(dh_q):
                dh_mild = True
                m_m = MILD_WEAK_RE.search(dh_q)
                if not dh_reason and m_m:
                    dh_reason = f"dhahabi_weak:{m_m.group(0)}"
                if "الذهبي" not in weakeners:
                    weakeners.append("الذهبي")
            elif DHAHABI_HASAN_RE.search(dh_q):
                dh_hasan = True
            elif DHAHABI_SAHIH_RE.search(dh_q):
                dh_sahih = True
            elif COND_ONLY_RE.search(dh_q):
                dh_cond_only = True

            # Also check if editors ('نقول:') or Ibn Hajar AFTER Dhahabi in the SAME footnote add a verdict!
            after_dh = fn_scrubbed[fn_scrubbed.find(dh_q[:25]) + len(dh_q[:25]) :] if dh_q[:25] in fn_scrubbed else ""
            if after_dh:
                m_ed_sev = SEVERE_WEAK_RE.search(after_dh)
                if m_ed_sev and not re.search(r"(?:وثقه|صحح|حسن|تابعه|لا باس به)", after_dh):
                    other_severe = True
                    if not other_reason:
                        other_reason = f"editor_severe:{m_ed_sev.group(0)}"
                for wn in _extract_named_scholars(after_dh, WEAKENER_NAME_PATTERNS):
                    if wn not in weakeners and (SEVERE_WEAK_RE.search(after_dh) or MILD_WEAK_RE.search(after_dh)):
                        weakeners.append(wn)
            continue

        # D. Non-Dhahabi footnotes (Ibn Hajar in Ithaf/Lisan, Iraqi, Ibn al-Mulaqqin, Dar al-Minhaj editors)
        # Guard: Ignore pure 'إتحاف المهرة (vol/pg - num).' unless followed by actual critique!
        fn_after_ithaf = re.sub(r"^اتحاف المهره\s*\(?[0-9\s/\-]+\)?[\.\s،]*", "", fn_scrubbed).strip()
        if not fn_after_ithaf:
            continue
        # Guard against biographical reference to a DIFFERENT hadith ('سيأتي برقم ... متروك' is still this narrator;
        # ignore 'وفي الباب عن...' or 'وقد روى المصنف في ...' if it is about another hadith!)
        eval_span = re.split(r"(?:\bوفي الباب\b|\bوفي هذا الباب\b)", fn_after_ithaf)[0]

        m_osev = SEVERE_WEAK_RE.search(eval_span)
        m_omild = MILD_WEAK_RE.search(eval_span)
        if m_osev:
            other_severe = True
            if not other_reason:
                other_reason = f"critic_severe:{m_osev.group(0)}"
            if not other_snippet:
                other_snippet = fn_clean[:200]
            relevant_fn_snippets.append(fn_clean[:180])
            for wn in _extract_named_scholars(fn_scrubbed, WEAKENER_NAME_PATTERNS):
                if wn not in weakeners:
                    weakeners.append(wn)
            if not weakeners:
                weakeners.append("دار المنهاج")
        elif m_omild:
            # Guard: don't treat 'روى مسلم عن مجهول' (#875) as weakening when already verified in Muslim!
            if not (in_bukhari or in_muslim):
                other_mild = True
                if not other_reason:
                    other_reason = f"critic_weak:{m_omild.group(0)}"
                if not other_snippet:
                    other_snippet = fn_clean[:200]
                relevant_fn_snippets.append(fn_clean[:180])
                for wn in _extract_named_scholars(fn_scrubbed, WEAKENER_NAME_PATTERNS):
                    if wn not in weakeners:
                        weakeners.append(wn)
                if not weakeners:
                    weakeners.append("دار المنهاج")
        elif COND_ONLY_RE.search(eval_span):
            other_cond_only = True
            relevant_fn_snippets.append(fn_clean[:180])

    # Build concise raw_footnote & note summary
    raw_fn_joined = " | ".join(dict.fromkeys(relevant_fn_snippets))[:550]
    hakim_short = hakim_clean.splitlines()[0][:150] if hakim_clean else (inherited_hakim_note[:120] if inherited_hakim_auth else "")

    def _compose_note(prefix: str = "") -> str:
        parts = []
        if prefix:
            parts.append(prefix)
        if hakim_short:
            parts.append(f"الحاكم: {hakim_short}")
        if dh_snippet:
            parts.append(dh_snippet[:180])
        elif other_snippet:
            parts.append(other_snippet[:180])
        elif relevant_fn_snippets:
            parts.append(relevant_fn_snippets[0][:160])
        return " | ".join(parts)[:380]

    # 3. Deterministic Four-Voice Reconciliation Priority
    # Priority 1: Verified in Sahih al-Bukhari and/or Sahih Muslim (unrefuted)
    if in_bukhari or in_muslim:
        if in_bukhari and in_muslim:
            tag, who = "[في الصحيحين]", "البخاري ومسلم"
        elif in_bukhari:
            tag, who = "[في البخاري]", "البخاري"
        else:
            tag, who = "[في مسلم]", "مسلم"
        return MustadrakVerdict(
            grade_tier="sahih",
            grade_authenticated_by=who,
            grade_note_ar=_compose_note(tag),
            sahihayn_tag=tag,
            is_mawquf_hint=is_mawquf_hint,
            is_hakim_explicit=hakim_explicit_auth,
            raw_footnote=raw_fn_joined,
        )

    # Priority 2: Severe fabrication / consensus-weak (Dhahabi / Ibn Hajar / Minhaj)
    if dh_severe or other_severe:
        # Check if a NON-Hakim scholar authenticated/improved THIS hadith -> mukhtalaf!
        non_hakim_real = [s for s in non_hakim_auths if s != "الحاكم"]
        if non_hakim_real or dh_hasan or dh_sahih:
            auth_list = []
            if hakim_effective_auth:
                auth_list.append("الحاكم")
            for s in non_hakim_real:
                if s not in auth_list:
                    auth_list.append(s)
            if (dh_hasan or dh_sahih) and "الذهبي" not in auth_list:
                auth_list.append("الذهبي")
            w_list = weakeners[:3] if weakeners else ["الذهبي"]
            return MustadrakVerdict(
                grade_tier="mukhtalaf",
                grade_authenticated_by="، ".join(auth_list),
                grade_weakened_list=w_list,
                grade_note_ar=_compose_note(),
                is_mawquf_hint=is_mawquf_hint,
                is_hakim_explicit=hakim_explicit_auth,
                raw_footnote=raw_fn_joined,
            )
        # No non-Hakim authenticator -> quarantine in _dropped.jsonl (Hakim's known tasahul does NOT rescue severe fabrication!)
        w_list = weakeners[:3] if weakeners else (["الذهبي"] if dh_severe else ["دار المنهاج"])
        reason = dh_reason if dh_severe else (other_reason or "severe_weak")
        if hakim_effective_auth:
            reason = f"{reason}:hakim_tasahul"
        return MustadrakVerdict(
            grade_tier="daif_consensus",
            grade_weakened_list=w_list,
            grade_note_ar=_compose_note(),
            drop_reason=reason,
            is_mawquf_hint=is_mawquf_hint,
            is_hakim_explicit=hakim_explicit_auth,
            raw_footnote=raw_fn_joined,
        )

    # Priority 3: Dhahabi explicitly says 'بل هو حسن / إسناده صالح' or 'صحيح / سنده جيد' with ZERO severe/mild weakening
    if (dh_hasan or dh_sahih) and not (dh_mild or other_mild):
        tier: GradeTier = "hasan" if (dh_hasan and not dh_sahih) else "sahih"
        auth_who = "الحاكم، والذهبي" if hakim_effective_auth else "الذهبي"
        return MustadrakVerdict(
            grade_tier=tier,
            grade_authenticated_by=auth_who,
            grade_note_ar=_compose_note(),
            is_mawquf_hint=is_mawquf_hint,
            is_hakim_explicit=hakim_explicit_auth,
            raw_footnote=raw_fn_joined,
        )

    # Priority 4: Mild weakening / interruption / narrator weakness (Dhahabi / Ibn Hajar / Minhaj)
    if dh_mild or other_mild:
        if hakim_effective_auth or non_hakim_auths or dh_hasan or dh_sahih:
            auth_list = []
            if hakim_effective_auth:
                auth_list.append("الحاكم")
            for s in non_hakim_auths:
                if s not in auth_list:
                    auth_list.append(s)
            if (dh_hasan or dh_sahih) and "الذهبي" not in auth_list:
                auth_list.append("الذهبي")
            w_list = weakeners[:3] if weakeners else (["الذهبي"] if dh_mild else ["دار المنهاج"])
            return MustadrakVerdict(
                grade_tier="mukhtalaf",
                grade_authenticated_by="، ".join(auth_list),
                grade_weakened_list=w_list,
                grade_note_ar=_compose_note(),
                is_mawquf_hint=is_mawquf_hint,
                is_hakim_explicit=hakim_explicit_auth,
                raw_footnote=raw_fn_joined,
            )
        # Hakim was SILENT (or shahid-only) AND nobody authenticated it -> consensus-weak quarantine!
        w_list = weakeners[:3] if weakeners else (["الذهبي"] if dh_mild else ["دار المنهاج"])
        reason = dh_reason if dh_mild else (other_reason or "silent_hakim_weak")
        return MustadrakVerdict(
            grade_tier="daif_consensus",
            grade_weakened_list=w_list,
            grade_note_ar=_compose_note(),
            drop_reason=reason,
            is_mawquf_hint=is_mawquf_hint,
            is_hakim_explicit=hakim_explicit_auth,
            raw_footnote=raw_fn_joined,
        )

    # Priority 5: Non-Hakim scholar authenticated a Hakim-silent hadith (with zero weakening)
    if non_hakim_auths and not hakim_effective_auth:
        return MustadrakVerdict(
            grade_tier="sahih",
            grade_authenticated_by="، ".join(non_hakim_auths),
            grade_note_ar=_compose_note(),
            is_mawquf_hint=is_mawquf_hint,
            is_hakim_explicit=False,
            raw_footnote=raw_fn_joined,
        )

    # Priority 6: Explicit Hakim authentication (direct or Ithaf-group inherited), unopposed by Dhahabi/Minhaj
    if hakim_effective_auth:
        auth_label = "الحاكم (وأقره الذهبي في التلخيص)"
        if dh_cond_only or other_cond_only:
            # Condition-only caveat (e.g., 'لم يحتج مسلم بفلان') preserved transparently in grade_note_ar
            return MustadrakVerdict(
                grade_tier="sahih",
                grade_authenticated_by=auth_label,
                grade_note_ar=_compose_note("[ملاحظة شرط]"),
                is_mawquf_hint=is_mawquf_hint,
                is_hakim_explicit=hakim_explicit_auth,
                raw_footnote=raw_fn_joined,
            )
        return MustadrakVerdict(
            grade_tier="sahih",
            grade_authenticated_by=auth_label,
            grade_note_ar=_compose_note(),
            is_mawquf_hint=is_mawquf_hint,
            is_hakim_explicit=hakim_explicit_auth,
            raw_footnote=raw_fn_joined,
        )

    # Priority 7: Truly silent Hakim + no Dhahabi/Ibn Hajar/Minhaj verdict -> honest 'unknown' for Stage B!
    note = _compose_note("سكت عنه الحاكم") if (hakim_short or relevant_fn_snippets) else "سكت عنه الحاكم (يرث حكمه في Stage B)"
    return MustadrakVerdict(
        grade_tier="unknown",
        grade_note_ar=note,
        is_mawquf_hint=is_mawquf_hint,
        is_hakim_explicit=False,
        raw_footnote=raw_fn_joined,
    )


# ---------------------------------------------------------------------------
# 7. Isnad Stripping, Sahabi Extraction & Narration Type Classification
# ---------------------------------------------------------------------------

_SPEAKER_SPILLOVER_UNVOC_RE = re.compile(
    r"(?:،\s*|\s+)(?:"
    r"(?:قال|قالت|قالا|قالوا|يقول|تقول|يقولون|يرفعه|رفعه|يقرا)\b|"
    r"(?:ان|انه|انها|انهم|عن\s+(?:النبي|رسول)|في\s+قوله|في\s+قول\s+الله|في\s+تسميه|"
    r"في\s+حديث|وفي\s+حديث|نحوا\s+من|مثل\s+حديث|بمثله|بنحوه|فذكر|ذكر\s+نسب|"
    r"اخبره|حدثه|اخبرته|حدثته|اخبرهم|حدثهم|اخبروه|حدثوه|مولي\s+رسول|زوج\s+(?:النبي|رسول)|"
    r"صاحب\s+رسول|كاتب\s+رسول|عم\s+رسول|عمه\s+رسول|وكان\s+من\s+اصحاب)\b)"
)

_EXT_ISNAD_LEAK_NORM_RE = re.compile(
    r"^(?:(?:و|ف)?(?:حدثن[اي]ه?|اخبرن[اي]ه?|انبان[اي]ه?|حدثتني|اخبرتني|ثنا|ثني|ابنا|نا\s|"
    r"انا\s+(?:ابو|ابي|ابن|محمد|احمد|عبد|سفيان|مالك|شعبه|الربيع|هشام|هشيم|وكيع|جرير|يحيي|يزيد|اسماعيل|اسحاق|سعيد|سليمان|خالد|حماد|معمر|الليث|الوليد|القاسم|يونس|عمرو|عمر|علي|عيسي|موسي|بشر|بكر|جعفر|حفص|زيد|سالم|سهل|صالح|طلحه|عباد|عبيد|عطاء|عقبه|قتاده|قيس|كثير|معاويه|مغيره|نافع|وهب)\b)|"
    r"عن\s+[ا-ي]+\s+بن\s+[ا-ي]+\s+عن\s+)"
)


def _has_leading_isnad_leak(cand_orig: str) -> bool:
    cn = normalize_ar(cand_orig)
    if not cn:
        return False
    if re.match(r"^(?:حدثن[اي]|اخبرن[اي])\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b", cn):
        return False
    return bool(ISNAD_LEAK_RE.search(cn[:90]) or _EXT_ISNAD_LEAK_NORM_RE.match(cn[:120]))


def _clean_speaker_name(name: str) -> str:
    s = clean_raw_markup(name, preserve_newlines=False)
    s = re.sub(r"[\uFD40-\uFDFF]", "", s)
    s = re.sub(r"\s*رض[يى]\s+الله\s+عن(?:ه|ها|هما|هم|هن)\s*", "", s)
    s = re.sub(r"\s*رحم(?:ه|هم|ها)\s+الله\s*", "", s)
    # A clean narrator name never contains colons, Quran braces, quotes, semicolons, or newlines
    s = re.split(r"[:﴿\"«؛\n]", s)[0]
    # Strip trailing editorial parenthetical/dash glosses ('- يعني...', '- وكان من أصحاب...', '- رفعه...')
    s = re.sub(
        r"\s*[-–—\(]\s*(?:يعني|وهو|وهي|وكان|وكانت|قال|رجل|رضي|رحم|يريد|رفعه|يرفعه|ويقال|وقيل)[^-–—\)]*[-–—\)]?.*$",
        "",
        s,
    )
    # Strip leading 'بالحديث ' / 'بهذا الحديث ' artifacts (e.g. #349)
    s_unvoc = strip_diacritics(s).translate(ARABIC_CHAR_MAP)
    m_lead = re.match(r"^\s*(?:بالحديث|بهذا\s+الحديث)\s+", s_unvoc)
    if m_lead:
        s = s[_map_clean_pos_to_orig(s, m_lead.end()) :]
        s_unvoc = strip_diacritics(s).translate(ARABIC_CHAR_MAP)
    # Cut any trailing Matn / verb / clause spillover cleanly using unvocalized alignment
    m_spill = _SPEAKER_SPILLOVER_UNVOC_RE.search(s_unvoc)
    if m_spill and m_spill.start() >= 2:
        s = s[: _map_clean_pos_to_orig(s, m_spill.start())]
    s = re.sub(r"\s+", " ", s).strip(" ،,:؛.-ـ«»\"'()[]")
    sn = normalize_ar(s)
    if not sn or len(sn) < 2 or NON_SAHABI_NAMES_RE.match(sn):
        return ""
    if len(s) > 95:
        cut_sp = s.rfind(" ", 0, 95)
        s = s[:cut_sp].strip(" ،,:؛.-ـ") if cut_sp > 20 else s[:95]
    return s


def _extract_last_narrator_from_isnad(isnad_orig: str) -> str:
    """Extract the final narrator (Sahabi/Tabi'i/Historian) from a vocalized isnad prefix."""
    if not isnad_orig:
        return ""
    unvoc = strip_diacritics(isnad_orig).translate(ARABIC_CHAR_MAP)
    # Split on all isnad transmission connectors (including verb-first أخبره/حدثه and سمع <narrator>)
    sep_re = re.compile(
        r"(?:^|[\s،,:؛\-])(?:و\s*|ف\s*)?(?:"
        r"حدثن[اي]ه?|حدثكم|حدثتني|اخبرن[اي]ه?|اخبرتني|انبان[اي]ه?|اخيرنا|احبرنا|خبرني|اخرجنا|"
        r"ثنا|ثني|ابنا|نا|نبا|عن|"
        r"(?:(?:انه|انها)\s+)?سمع(?:ت)?(?=\s+(?!رسول|النبي|نبي\s+الله))|"
        r"(?:حدثه|حدثها|حدثهم|حدثته|اخبره|اخبرها|اخبرتهم|اخبرته|انباه)"
        r"(?=\s+(?!(?:ان|انه|انها|قال|قالت|عن\s+(?:النبي|رسول)|رسول\s+الله|النبي)\b)\S)"
        r")\s+"
    )
    matches = list(sep_re.finditer(unvoc))
    if not matches:
        return ""
    tail_start = matches[-1].end()
    tail_sub = unvoc[tail_start:]
    ana_m = list(ABBREV_ANA_UNVOC_RE.finditer(tail_sub))
    if ana_m:
        tail_start = tail_start + ana_m[-1].end()
        tail_sub = unvoc[tail_start:]

    # Handle subject-first 'أن <الراوي> أخبره / حدثه / حدثهم / أخبروه' inside the tail segment (e.g. #56, #98, #997, #2570)
    m_subj = list(
        re.finditer(
            r"(?:^|[\s،,:؛])ان\s+([^\n،:؛\"«﴿]{2,55}?)\s+(?:اخبره|حدثه|اخبرته|حدثته|اخبرهم|حدثهم|اخبروه|حدثوه)\b",
            tail_sub,
        )
    )
    if m_subj:
        sm = m_subj[-1]
        s_o = _map_clean_pos_to_orig(isnad_orig, tail_start + sm.start(1))
        e_o = _map_clean_pos_to_orig(isnad_orig, tail_start + sm.end(1), include_diac=True)
        subj_cand = _clean_speaker_name(isnad_orig[s_o:e_o])
        if subj_cand:
            return subj_cand

    orig_start = _map_clean_pos_to_orig(isnad_orig, tail_start)
    cand = _clean_speaker_name(isnad_orig[orig_start:])
    cand_norm = normalize_ar(cand)
    if cand_norm in ("ابيه", "جده", "امه", "عمه") and len(matches) >= 2:
        prev_s = _map_clean_pos_to_orig(isnad_orig, matches[-2].end())
        prev_e = _map_clean_pos_to_orig(isnad_orig, matches[-1].start())
        prev_name = _clean_speaker_name(isnad_orig[prev_s:prev_e])
        m_ibn = re.search(r"(?:ابن|بن)\s+(.+)$", prev_name)
        if cand_norm == "ابيه" and m_ibn:
            father = _clean_speaker_name(m_ibn.group(1))
            if father:
                return father
        if prev_name:
            return f"{prev_name} (عن {cand})"
    return cand


def _is_bare_leadin_chain(clean_body: str) -> bool:
    """Detect shared-Matn bare lead-in chains ending in 'قالا: ثنا <شيخ>.' with ZERO Matn (e.g. #265, #302)."""
    if not clean_body or '"' in clean_body or "«" in clean_body or "﴿" in clean_body:
        return False
    unvoc = strip_diacritics(clean_body).translate(ARABIC_CHAR_MAP).strip()
    if len(unvoc) > 520 or not ISNAD_CHAIN_START_UNVOC_RE.match(unvoc):
        return False
    if PROPHET_ANCHOR_NORM_RE.search(normalize_ar(unvoc)):
        return False
    return bool(BARE_LEADIN_TAIL_UNVOC_RE.search(unvoc))


def _is_ref_only_stub(clean_body: str) -> bool:
    """Detect pure chain-only reference stubs ('... بمثله / فذكره / pure mutaba'ah chain') with no new Matn."""
    if not clean_body or '"' in clean_body or "«" in clean_body or "﴿" in clean_body:
        return False
    # Strip any trailing Hakim bridge line like 'ومنهم <فلان>:' before evaluating stub ending
    body_lines = clean_body.splitlines()
    while len(body_lines) > 1:
        tail_u = strip_diacritics(body_lines[-1]).translate(ARABIC_CHAR_MAP).strip()
        if HAKIM_TRAILING_BRIDGE_UNVOC_RE.match(tail_u) or re.match(r"^(?:و)?منهم\s+[^\n:]{2,55}:\s*$", tail_u):
            body_lines.pop()
        else:
            break
    unvoc = strip_diacritics("\n".join(body_lines)).translate(ARABIC_CHAR_MAP).strip()
    if ZIYADAH_GUARD_UNVOC_RE.search(unvoc):
        return False
    if not ISNAD_CHAIN_START_UNVOC_RE.match(unvoc):
        return False
    if len(unvoc) > 680:
        return False
    if REF_ONLY_STUB_UNVOC_RE.search(unvoc):
        return True
    # Pure chain-only mutaba'at (#8447..#8458, #4963, #5643, #7096) with ZERO Matn speech/narrative
    if PURE_CHAIN_NO_MATN_UNVOC_RE.match(unvoc):
        norm_u = normalize_ar(unvoc)
        if not re.search(
            r"(?:رسول\s+الله|النبي|قال\s*:|قالت\s*:|يقولون\s*:|في\s+قوله|في\s+تسميه|"
            r"فذكر\s+نسب|توفي|ولد\s+سنه|قتل\s+يوم|شهد\s+بدرا|اسلم\s+)",
            norm_u,
        ):
            return True
    return False


_EARLIEST_MATN_OPEN_UNVOC_RE = re.compile(
    r"(?:[\"«﴿]|"
    r"(?:قال|قالت|قالا|قالوا|يقول|تقول|يقولون|اخبره|حدثه|اخبروه|حدثوه)\s*:(?!\s*(?:و\s*|ف\s*)?(?:"
    r"حدثن[اي]ه?|اخبرن[اي]ه?|انبان[اي]ه?|حدثتني|اخبرتني|اخيرن|احبرن|خبرن|اخرجن|"
    r"ثنا|ثني|انا\s+(?!رسول|النبي)|ابنا|نا\s|نبا|كتب\s+الي|عن\s+|"
    r"سمعت\s+(?!رسول|النبي|نبي\s+الله)[^\n:]{2,55}(?:يقول|قال|يحدث|عن)))|"
    r"(?:،\s*|\s+)قال\s+[ا-ي]+(?:\s+[ا-ي]+){0,2}\s*:(?!\s*(?:و\s*|ف\s*)?(?:حدثن|اخبرن|انبان|ثنا|انا|ابنا|نا\s|عن\s+))|"
    r"(?:،\s*|\s+)في\s+قوله\s+(?:تعالي|عز\s+وجل|تبارك|سبحانه|[\uFDFF\uFD4E\uFDFE]|﴿)|"
    r"(?:،\s*|\s+)في\s+قول\s+الله\b|"
    r"(?:،\s*|\s+)في\s+(?:تسميه|ذكر)\s+من\b|"
    r"(?:،\s*|\s+)ممن\s+(?:هاجر|شهد|اسلم|قتل|بايع)\b|"
    r"(?:،\s*|\s+)(?:فذكر|ذكر)\s+(?:نسب|نسبه|هذا\s+النسب|ما\s+اوصي|مناقب|فضايل|اسلام|هجره|وفاه|قتل|قصه)\b|"
    r":\s+(?=(?:اخذ|جاء|دخل|خرج|صلي|كان|كانت|راي|سمع|قتل|مات|توفي|اسلم|هاجر|تزوج|بعث|دعا|وقف|قعد|قام|مر|نزل)\b)|"
    r"،\s*وكان\s+(?:قد\s+)?(?:شهد|اسلم|هاجر|يكني|من\s+(?:اصحاب|كبراء|خيار|سادات))\b|"
    r"،\s*ف[ا-ي]+\s+بن\s+[ا-ي]+،\s*و[^\n]{2,65}اخوان\b|"
    r"؛\s*ان\s+(?![^\n،؛]{2,40}\s+(?:اخبره|حدثه|اخبرته|حدثته)\b)|"
    r"(?:،\s*|\s+)(?:انه|انها|انهما|انهم)\s+(?:كان|كانت|كانا|كانوا|صلي|توضا|قرا|قال|قالت|نهي|امر|مات|قتل|اسلم|هاجر|تزوج|ولي|كتب|بعث|دعا|دخل|خرج|قدم|خطب|شهد|استشهد|توفي|قبض|كني|ولد|عاش|اراد)\b)"
)

_INTERMEDIATE_CHAIN_UNVOC_RE = re.compile(
    r"\b(?:عن\s+(?!النبي|رسول)|حدثن[اي]ه?|اخبرن[اي]ه?|حدثتني|اخبرتني|"
    r"اخبره|حدثه|اخبرته|حدثته|ثنا|ثني|انا\s+|ابنا|سمع(?:ت)?\s+(?!رسول|النبي))"
)


def extract_mustadrak_sahabi_and_matn(
    body_paras: list[_ParaLine],
    *,
    prev_sahabi: str = "",
) -> tuple[str, str, bool]:
    """Strip multi-line Mustadrak isnad chains & return (sahabi_name, matn_original, has_isnad)."""
    lines = [clean_mustadrak_text(p.text) for p in body_paras]
    lines = [ln for ln in lines if ln]
    if not lines:
        return "", "", False

    # Step 0: Strip leading Hakim dictation header ('حدثنا الحاكم ... إملاءً في شهر ...') on Line 0
    ln0_unvoc = strip_diacritics(lines[0]).translate(ARABIC_CHAR_MAP)
    m_imla = HAKIM_IMLA_PREFIX_UNVOC_RE.match(ln0_unvoc)
    if m_imla:
        cut = _map_clean_pos_to_orig(lines[0], m_imla.end())
        rest = lines[0][cut:].lstrip(" ،,:؛.-ـ")
        if rest:
            lines[0] = rest
    elif HAKIM_IMLA_HEADER_UNVOC_RE.match(ln0_unvoc) and len(lines) > 1:
        lines = lines[1:]

    # Step 1: Advance past pure pre-Matn converging isnad lines (874 multi-chain entries!)
    start_idx = 0
    while start_idx + 1 < len(lines):
        cur_ln = lines[start_idx]
        nxt_ln = lines[start_idx + 1]
        cur_unvoc = strip_diacritics(cur_ln).translate(ARABIC_CHAR_MAP)
        nxt_unvoc = strip_diacritics(nxt_ln).translate(ARABIC_CHAR_MAP)
        cur_has_matn = (
            '"' in cur_ln
            or "«" in cur_ln
            or "﴿" in cur_ln
            or bool(
                re.search(
                    r"(?:قال\s+رسول|قال\s+النبي|سمعت\s+رسول|سمعت\s+النبي|ان\s+رسول|ان\s+النبي|"
                    r"قال\s*:(?!\s*(?:و\s*|ف\s*)?(?:حدثن|اخبرن|انبان|ثنا|انا|ابنا|نا\s|سمعت)))",
                    cur_unvoc,
                )
            )
        )
        if not cur_has_matn and ISNAD_CHAIN_START_UNVOC_RE.match(cur_unvoc) and PURE_PRE_MATN_ISNAD_LINE_UNVOC_RE.match(nxt_unvoc):
            start_idx += 1
        else:
            break

    working = "\n".join(lines[start_idx:]).strip()
    if not working:
        return "", "", False

    unvoc = strip_diacritics(working).translate(ARABIC_CHAR_MAP)
    has_isnad = bool(ISNAD_CHAIN_START_UNVOC_RE.match(unvoc))

    # Special case: 'وبإسناده عن <صحابي> قال:' or 'وبهذا الإسناد ...'
    m_bi = re.match(r"^(?:و)?ب(?:اسناده|هذا\s+الاسناد)\s*[،,:]?\s*(.+)$", unvoc, re.DOTALL)
    if m_bi:
        cut_bi = _map_clean_pos_to_orig(working, m_bi.start(1))
        rest_bi = working[cut_bi:].lstrip(" ،,:؛.-ـ")
        sub_sah, sub_matn = extract_sahabi_and_matn(rest_bi)
        return (_clean_speaker_name(sub_sah) or prev_sahabi), sub_matn, True

    # Special case: No isnad opener at all (e.g. #2655 muallaq, #5597 rajaz poetry, bio without chain)
    if not has_isnad:
        sah, matn = extract_sahabi_and_matn(working)
        return _clean_speaker_name(sah), matn, False

    # Step 2: Locate Tahwil ('ح') BEFORE earliest Matn boundary / Prophet anchor
    m_early_init = _EARLIEST_MATN_OPEN_UNVOC_RE.search(unvoc, 0, min(len(unvoc), 950))
    early_init_pos = m_early_init.start() if m_early_init else len(unvoc)
    p_anchor_init = re.search(
        r"(?:(?:ان|عن|قال|سمعت|رايت|سالت|كان|نهي|امر|صلي|خطب|قضي|بعث|اتيت|شهدت|قدم|دخل|خرج)\s+(?:رسول\s+الله|النبي|نبي\s+الله)|"
        r"رسول\s+الله\s*[\uFDFA\uFD4C]|النبي\s*[\uFDFA\uFD4C])",
        unvoc,
    )
    anchor_init_pos = p_anchor_init.start() if p_anchor_init else len(unvoc)
    tahwil_limit = min(early_init_pos, anchor_init_pos, 900)

    tahwils = list(TAHWIL_RE.finditer(unvoc[:tahwil_limit]))
    chain_start = tahwils[-1].start() if tahwils else 0

    # Step 2.5: Compute exact earliest non-isnad Matn opener & Prophet anchor AFTER chain_start!
    # Nothing in Step 3 (Taraddi) or Step 4 (Prophet anchor) may jump PAST earliest_matn_pos!
    m_early = _EARLIEST_MATN_OPEN_UNVOC_RE.search(unvoc, chain_start, min(len(unvoc), chain_start + 950))
    earliest_matn_pos = m_early.start() if m_early else len(unvoc)

    p_anchor = re.search(
        r"(?:(?:ان|عن|قال|سمعت|رايت|سالت|كان|نهي|امر|صلي|خطب|قضي|بعث|اتيت|شهدت|قدم|دخل|خرج)\s+(?:رسول\s+الله|النبي|نبي\s+الله)|"
        r"رسول\s+الله\s*[\uFDFA\uFD4C]|النبي\s*[\uFDFA\uFD4C])",
        unvoc[chain_start:],
    )
    anchor_abs = (chain_start + p_anchor.start()) if p_anchor else len(unvoc)

    # Step 3: Check FIRST Taraddi ligature (﵁-﵅/﵍) strictly BEFORE earliest_matn_pos & anchor_abs!
    taraddi_limit = min(earliest_matn_pos + 2, anchor_abs + 2, chain_start + 900, len(unvoc))
    taraddi_re = re.compile(r"[\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D]|رض[يى]\s+الله\s+عن(?:ه|ها|هما|هم|هن)")
    t_matches = list(taraddi_re.finditer(unvoc, chain_start, taraddi_limit))
    for tm in t_matches:
        before_tm = unvoc[chain_start : tm.start()]
        if '"' in before_tm or "«" in before_tm or "﴿" in before_tm:
            break
        if not re.search(r"\b(?:عن|حدثن|اخبرن|ثنا|انا|ابنا|نا|سمعت|سمع)\b", before_tm):
            continue
        isnad_slice = working[_map_clean_pos_to_orig(working, chain_start) : _map_clean_pos_to_orig(working, tm.start())]
        sah = _extract_last_narrator_from_isnad(isnad_slice)
        cut_after = _map_clean_pos_to_orig(working, tm.end(), include_diac=True)
        cand = working[cut_after:].lstrip(" ،,:؛.-ـ\n")
        cand = re.sub(r"^[\uFD40-\uFD4F]+\s*", "", cand).lstrip(" ،,:؛.-ـ\n")
        if sah and len(normalize_ar(cand).split()) >= 2 and not _has_leading_isnad_leak(cand):
            return sah, cand, True

    # Step 4: Explicit Prophet anchor ONLY when it appears BEFORE earliest_matn_pos & is NOT a biographical epithet
    if p_anchor and anchor_abs <= earliest_matn_pos and anchor_abs <= chain_start + 900:
        before_p = unvoc[chain_start:anchor_abs]
        is_bio_epithet = bool(
            re.search(
                r"(?:مع|اصحاب|صاحب|عم|عمه|بنت|ابنه|اخت|زوج|مولي|كاتب|موذن|في\s+عهد|في\s+حياه|بعد\s+وفاه|قبل\s+وفاه)\s*$",
                before_p,
            )
        )
        if not is_bio_epithet:
            m_pre_p = list(
                re.finditer(
                    r"(?:^|[\s،,:؛])(?:عن|ان|انه\s+سمع|انها\s+سمعت|سمعت|سمع|حدثن[اي]|اخبرن[اي])\s+"
                    r"((?:(?!\s(?:عن|حدثن[اي]|اخبرن[اي]|ثنا|انا|ابنا)\s)[^\n،:؛\"«﴿]){2,55}?)"
                    r"\s*[،,:؛]?\s*(?=\b(?:قال|قالت|قالا|يقول|تقول|ان\s|انه\s|انها\s|عن\s+(?:النبي|رسول)|سمع\s|سمعت\s|راي\s|رايت\s|سالت\s|كان\s|كانت\s|في\s+قوله|لما\s))",
                    before_p,
                )
            )
            # Pick the LAST match with ZERO intermediate chain connectors before p_anchor (fixes #973!)
            for lm in reversed(m_pre_p):
                between = before_p[lm.end(1) :]
                if _INTERMEDIATE_CHAIN_UNVOC_RE.search(between):
                    continue
                abs_s = chain_start + lm.start(1)
                abs_e = chain_start + lm.end(1)
                sah_slice = working[_map_clean_pos_to_orig(working, chain_start) : _map_clean_pos_to_orig(working, abs_e, include_diac=True)]
                sah = _extract_last_narrator_from_isnad(sah_slice) or _clean_speaker_name(
                    working[_map_clean_pos_to_orig(working, abs_s) : _map_clean_pos_to_orig(working, abs_e, include_diac=True)]
                )
                cut_orig = _map_clean_pos_to_orig(working, abs_e, include_diac=True)
                cand = working[cut_orig:].lstrip(" ،,:؛.-ـ\n")
                if sah and len(normalize_ar(cand).split()) >= 2 and not _has_leading_isnad_leak(cand):
                    return sah, cand, True

            # Direct cut right at Prophet anchor (narrator directly before 'عن النبي ﷺ' / 'أن رسول الله ﷺ')
            isnad_slice = working[_map_clean_pos_to_orig(working, chain_start) : _map_clean_pos_to_orig(working, anchor_abs)]
            sah = _extract_last_narrator_from_isnad(isnad_slice)
            cut_orig = _map_clean_pos_to_orig(working, anchor_abs)
            cand = working[cut_orig:].lstrip(" ،,:؛.-ـ\n")
            cand_wc = len(normalize_ar(cand).split())
            min_direct_wc = 4 if re.match(r"^(?:رسول\s+الله|النبي)\b", normalize_ar(cand)) else 2
            if sah and cand_wc >= min_direct_wc and not _has_leading_isnad_leak(cand):
                return sah, cand, True

    # Step 5: Cut right at earliest_matn_pos (handles Athar, Tafsir, Biographical Tarajim #4889/#5023/#5334/#5534/#4578!)
    if earliest_matn_pos < len(unvoc):
        isnad_slice = working[_map_clean_pos_to_orig(working, chain_start) : _map_clean_pos_to_orig(working, earliest_matn_pos)]
        sah = _extract_last_narrator_from_isnad(isnad_slice)
        cut_orig = _map_clean_pos_to_orig(working, earliest_matn_pos)
        cand = working[cut_orig:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(cand).split()) >= 2 and not _has_leading_isnad_leak(cand):
            return sah, cand, True

    # Step 6: Generic fallback via common_arabic.extract_sahabi_and_matn, guarded against isnad leaks
    sah_fb, matn_fb = extract_sahabi_and_matn(working)
    if sah_fb and not _has_leading_isnad_leak(matn_fb):
        return _clean_speaker_name(sah_fb), matn_fb, True

    # Step 7: Final safety net for long chains ending in unpunctuated 'قال / كان / أن / سمعت / رأيت / لما'
    m_q = list(
        re.finditer(
            r"(?:^|[\s،,:؛])(?:عن|ثنا|حدثن[اي]|اخبرن[اي]|انبان[اي]|سمعت|سمع)\s+"
            r"((?:(?!\s(?:عن|ثنا|حدثن[اي]|اخبرن[اي]|انبان[اي])\s)[^\n،:؛\"«﴿]){2,55}?)"
            r"\s*[،,:]?\s*(?=\b(?:قال|قالت|قالا|قالوا|يقول|تقول|كان|كانت|ان|انه|انها|سمع|سمعت|راي|رايت|سيل|سالت|فيم[ن]|لما|في\s+تسميه|فذكر|ذكر\s+نسب)\b)",
            unvoc[chain_start : min(len(unvoc), chain_start + 850)],
        )
    )
    for lm in reversed(m_q):
        abs_e = chain_start + lm.end(1)
        isnad_slice = working[_map_clean_pos_to_orig(working, chain_start) : _map_clean_pos_to_orig(working, abs_e, include_diac=True)]
        sah = _extract_last_narrator_from_isnad(isnad_slice)
        cut_orig = _map_clean_pos_to_orig(working, abs_e, include_diac=True)
        cand = working[cut_orig:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(cand).split()) >= 2 and not _has_leading_isnad_leak(cand):
            return sah, cand, True

    return _clean_speaker_name(sah_fb), matn_fb, True


def classify_mustadrak_narration_type(
    *,
    matn_original: str,
    matn_clean: str,
    sahabi_name: str,
    has_isnad: bool,
    chapter_ar: str,
    verdict: MustadrakVerdict,
) -> NarrationType:
    """Classify into qudsi / marfu / muallaq / mawquf / maqtu with Quranic & Tarjamah guards."""
    # Expand ligatures & mask Quranic ﴿...﴾ blocks before checking Qudsi!
    expanded = expand_islamic_ligatures(matn_original)
    masked = QURAN_BLOCK_RE.sub(" __QURAN__ ", expanded)
    masked_unvoc = strip_diacritics(masked).translate(ARABIC_CHAR_MAP)

    has_prophet = bool(PROPHET_ANCHOR_NORM_RE.search(matn_clean))
    # Distinguish active prophetic narration from mere biographical mention ('شهد بدراً مع رسول الله ﷺ')
    if has_prophet:
        # Strip pure bio mentions and check if an active prophetic anchor remains
        stripped_bio = BIO_PROPHET_ONLY_RE.sub(" ", matn_clean)
        active_prophet = bool(PROPHET_ACTIVE_SPEECH_RE.search(matn_clean)) or bool(
            PROPHET_ANCHOR_NORM_RE.search(stripped_bio)
        )
    else:
        active_prophet = False

    # 1. Explicit Qudsi check (must be prophetic & outside Quranic citation)
    if active_prophet and QUDSI_UNVOC_RE.search(masked_unvoc):
        # Guard against narrative verse introductions like 'حتى أنزل الله' or 'تلا قول الله'
        if not re.search(r"(?:انزل\s+الله|فنزل\s+قول\s+الله|تلا\s+قول\s+الله|في\s+قول\s+الله)", masked_unvoc):
            return "qudsi"

    # 2. Explicit Mawquf ruling by Dhahabi or Hakim (when not active marfu OR explicitly ruled وقف)
    if verdict.is_mawquf_hint and not active_prophet:
        return "mawquf"

    # 3. Unchained / Muallaq narrations (e.g. #2655)
    if not has_isnad and active_prophet:
        return "muallaq"

    # 4. Active Prophetic Marfu'
    if active_prophet:
        return "marfu"

    # 5. Non-prophetic entries: distinguish Mawquf (Companion) vs Maqtu (Historian / Tabi'i / Tarjamah)
    sah_norm = normalize_ar(sahabi_name)
    if not has_isnad:
        return "maqtu"
    if sah_norm and BIO_HISTORIANS_NORM_RE.match(sah_norm):
        return "maqtu"
    # In معرفة الصحابة / تواريخ المتقدمين, biographical descriptions ('ولد سنة / قتل يوم / عاش ستين سنة / يكنى أبا...')
    if re.search(r"(?:معرفه الصحابه|تواريخ المتقدمين|المغازي|الهجره|ذكر مناقب|ذكر )", normalize_ar(chapter_ar)):
        if re.search(
            r"^(?:قال\s*:?\s*)?(?:عاش\s+|ولد\s+|قتل\s+|توفي\s+|اسلم\s+|شهد\s+بدرا|كان\s+يكني|يكني\s+|كنيته\s+|"
            r"امه\s+|وابوه\s+|فيمن\s+هاجر|تسميه\s+|من\s+بني\s+|[ا-ي]+\s+بن\s+[ا-ي]+\s+بن\s+[ا-ي]+)",
            matn_clean,
        ):
            return "maqtu"
    # If speaker has Taraddi or is not in Tabi'i/Historian list -> Mawquf (Companion athar / tafsir)
    if sah_norm:
        return "mawquf"
    return "maqtu"


# ---------------------------------------------------------------------------
# 8. Main Parser Class
# ---------------------------------------------------------------------------

@register_parser
class MustadrakParser(BaseBookParser):
    """Isolated Stage A parser for Al-Mustadrak ala al-Sahihayn (turath_id=1200)."""

    book_id = 1200

    @property
    def expected_hadith_count(self) -> int:
        # 9,060 numbered range minus 1 true print gap (#6194) + 2 marginal/dup (#4577 م, #6879 م) = 9,061
        return 9061

    def _build_heading_lookup(self) -> dict[int, tuple[int, str]]:
        """Map toc-N integer id (1-based index in headings list) or page headings for inline tracking."""
        lookup: dict[int, tuple[int, str]] = {}
        for i, h in enumerate(self.indexes.get("headings", []), 1):
            lvl = int(h.get("level") or 2)
            title = clean_raw_markup(str(h.get("title") or ""), preserve_newlines=False)
            lookup[i] = (lvl, title)
        return lookup

    def parse(self) -> list[RawExtractedItem]:
        non_auth = self.non_author_pages
        pages = self.pages

        # Pass 1: Split every author page (153..5702) into body + footnote and stitch all 27,506 footnotes
        pages_footnotes: list[tuple[int, str]] = []
        author_pages: list[tuple[int, str | None, int | None, str]] = []
        for idx0, pg in enumerate(pages):
            idx1 = idx0 + 1
            if idx1 in non_auth or idx1 < 153:
                continue
            vol_val = pg.get("vol")
            vol = str(vol_val) if vol_val is not None else None
            page_raw = pg.get("page")
            page_num = parse_arabic_int(str(page_raw)) if page_raw is not None else None
            body, fn = split_page_footnote(html.unescape(str(pg.get("text") or "")))
            pages_footnotes.append((idx1, fn))
            if idx1 >= AUTHOR_FIRST_HADITH_PAGE:
                author_pages.append((idx1, vol, page_num, body))

        fn_map = stitch_mustadrak_footnotes(pages_footnotes)

        # Pass 2: Segment author pages (156..5702) into raw hadith blocks with live inline chapter tracking
        heading_lookup = self._build_heading_lookup()
        heading_stack: list[tuple[int, str]] = []
        # Seed heading stack with headings prior to page 156 (none needed since p156 is L1 كتاب الإيمان)

        def _push_heading(lvl: int, title: str) -> None:
            if not title:
                return
            while heading_stack and heading_stack[-1][0] >= lvl:
                heading_stack.pop()
            heading_stack.append((lvl, title))

        def _current_chapter(p_idx: int) -> str:
            if heading_stack:
                return " > ".join(t for _, t in heading_stack)
            return self.heading_tracker.path_for_page(p_idx)

        raw_blocks: list[dict[str, Any]] = []
        cur: dict[str, Any] | None = None
        seen_num_strs: set[str] = set()

        def _flush_cur() -> None:
            nonlocal cur
            if cur is not None:
                raw_blocks.append(cur)
                cur = None

        for idx1, vol, page_num, body in author_pages:
            # First normalize the 1 multi-line <span data-type="title"> (p2542) onto a single line
            body_norm_span = TITLE_SPAN_FULL_RE.sub(
                lambda m: "\n" + re.sub(r"\s*\n\s*", " ", m.group(0)) + "\n",
                body,
            )
            for raw_ln in body_norm_span.splitlines():
                ln = raw_ln.strip()
                if not ln or STAR_SEP_LINE_RE.match(ln) or BASMALAH_ONLY_RE.match(ln):
                    continue
                # Heading span line -> flush current hadith (prevents 46 unnumbered preambles leaking!) and update stack
                if "<span" in ln.lower():
                    _flush_cur()
                    for sm in TITLE_SPAN_FULL_RE.finditer(ln):
                        attrs, inner = sm.group(1), sm.group(2)
                        title_txt = clean_mustadrak_text(inner)
                        m_lvl = DATA_LEVEL_RE.search(attrs)
                        m_toc = TOC_ID_RE.search(attrs)
                        if m_lvl:
                            lvl = int(m_lvl.group(1))
                        elif m_toc and int(m_toc.group(1)) in heading_lookup:
                            lvl = heading_lookup[int(m_toc.group(1))][0]
                        else:
                            lvl = 2
                        _push_heading(lvl, title_txt)
                    continue

                if re.match(r"^(?:\(\^[٠-٩0-9]{1,2}\)|[-–—:\.\s])+$", ln):
                    continue

                # Special recovery of unnumbered #2655 on p=1676
                if idx1 == 1676 and cur is not None and cur["num_str"] == "2654" and UNNUM_2655_LINE_RE.match(ln):
                    _flush_cur()
                    seen_num_strs.add("2655")
                    cur = {
                        "num_str": "2655",
                        "vol": vol,
                        "page_num": page_num,
                        "start_p": idx1,
                        "chapter_ar": _current_chapter(idx1),
                        "raw_lines": [(idx1, ln)],
                    }
                    continue

                m_num = HADITH_NUM_LINE_RE.match(ln)
                if m_num:
                    _flush_cur()
                    n_int = parse_arabic_int(m_num.group(1))
                    is_mukarrar = bool(m_num.group(2))
                    base_str = str(n_int) if n_int is not None else m_num.group(1)
                    num_str = f"{base_str} (م)" if is_mukarrar else base_str
                    # Disambiguate printed duplicate #6879 (p4298)
                    if num_str in seen_num_strs:
                        num_str = f"{base_str} (م)"
                    seen_num_strs.add(num_str)
                    cur = {
                        "num_str": num_str,
                        "vol": vol,
                        "page_num": page_num,
                        "start_p": idx1,
                        "chapter_ar": _current_chapter(idx1),
                        "raw_lines": [(idx1, m_num.group(3))] if m_num.group(3).strip() else [],
                    }
                    continue

                if cur is not None:
                    cur["raw_lines"].append((idx1, ln))

        _flush_cur()

        # Pass 3: Merge cross-page wrapped lines, separate Hakim commentary, and collect footnotes + Ithaf IDs
        parsed_meta: list[dict[str, Any]] = []
        for blk in raw_blocks:
            paras = _merge_wrapped_lines(blk["raw_lines"], fn_map)
            body_paras, comm_paras = separate_hakim_commentary(paras, fn_map)

            # Collect all unique footnotes (prioritizing verdict/commentary footnotes first, then body footnotes)
            all_refs: list[tuple[int, int]] = []
            for p in comm_paras + body_paras:
                for r in p.page_refs:
                    if r not in all_refs:
                        all_refs.append(r)
            fns = [fn_map[r] for r in all_refs]

            ithaf_ids: set[int] = set()
            for f in fns:
                for im in ITHAF_NUM_RE.finditer(f):
                    ithaf_ids.add(int(im.group(1).translate(ARABIC_CHAR_MAP)))

            hakim_comm_text = "\n".join(p.text for p in comm_paras)
            hakim_clean = clean_mustadrak_text(hakim_comm_text)
            hakim_norm = normalize_ar(hakim_clean)
            has_direct_hakim_auth = bool(HAKIM_AUTH_NORM_RE.search(hakim_norm))
            parsed_meta.append(
                {
                    "blk": blk,
                    "body_paras": body_paras,
                    "comm_paras": comm_paras,
                    "hakim_comm_text": hakim_comm_text,
                    "hakim_short": hakim_clean.splitlines()[0][:130] if hakim_clean else "",
                    "has_direct_hakim_auth": has_direct_hakim_auth,
                    "fns": fns,
                    "ithaf_ids": ithaf_ids,
                }
            )

        # Pass 4: Build RawExtractedItem records with Ithaf-group Hakim inheritance & forward/backward stub folding
        items: list[RawExtractedItem] = []
        pending_leadins: list[dict[str, Any]] = []
        last_sahabi = ""

        for i, entry in enumerate(parsed_meta):
            blk = entry["blk"]
            body_paras = entry["body_paras"]

            # Check adjacent Ithaf-ID shared-group Hakim verdict (within +/- 4 blocks, e.g. #1/#2, #33/#34/#35, #800/#801/#802)
            inh_hakim_auth = False
            inh_hakim_note = ""
            if not entry["has_direct_hakim_auth"] and entry["ithaf_ids"]:
                my_ids = entry["ithaf_ids"]
                for offset in (1, -1, 2, -2, 3, -3, 4, -4):
                    j = i + offset
                    if 0 <= j < len(parsed_meta):
                        nb = parsed_meta[j]
                        if nb["has_direct_hakim_auth"] and (my_ids & nb["ithaf_ids"]):
                            inh_hakim_auth = True
                            inh_hakim_note = f"حكم مجموعة الإتحاف (#{nb['blk']['num_str']}): {nb['hakim_short']}"
                            break

            verdict = classify_mustadrak_verdict(
                hakim_commentary=entry["hakim_comm_text"],
                footnotes=entry["fns"],
                inherited_hakim_auth=inh_hakim_auth,
                inherited_hakim_note=inh_hakim_note,
            )

            body_joined_clean = clean_mustadrak_text("\n".join(p.text for p in body_paras))

            # Forward-fold bare shared-Matn lead-in chains ('قالا: ثنا سفيان.', e.g. #265 -> #266, #302 -> #303)
            if i + 1 < len(parsed_meta) and _is_bare_leadin_chain(body_joined_clean):
                pending_leadins.append(
                    {
                        "vol": blk["vol"],
                        "page_num": blk["page_num"],
                        "hadith_num": blk["num_str"],
                        "chapter_ar": blk["chapter_ar"],
                        "grade_tier": verdict.grade_tier,
                        "leadin_stub": True,
                    }
                )
                continue

            # Backward-fold ref-only short stubs & pure-chain mutaba'at (#282, #357, #8447..#8458) into preceding item
            if items and _is_ref_only_stub(body_joined_clean):
                items[-1].internal_takhrij.append(
                    {
                        "vol": blk["vol"],
                        "page_num": blk["page_num"],
                        "hadith_num": blk["num_str"],
                        "chapter_ar": blk["chapter_ar"],
                        "grade_tier": verdict.grade_tier,
                        "narration_type": items[-1].narration_type,
                        "ref_stub": True,
                    }
                )
                continue

            sahabi, matn_orig, has_isnad = extract_mustadrak_sahabi_and_matn(
                body_paras, prev_sahabi=last_sahabi
            )
            matn_orig = clean_mustadrak_text(matn_orig).lstrip(" ،,:؛.-ـ")
            matn_clean = normalize_ar(matn_orig)
            if not matn_clean or len(matn_clean.split()) < 2:
                # Fail-safe fallback: keep cleaned full body rather than dropping an entry silently
                matn_orig = body_joined_clean
                matn_clean = normalize_ar(matn_orig)

            if sahabi:
                last_sahabi = sahabi

            ntype = classify_mustadrak_narration_type(
                matn_original=matn_orig,
                matn_clean=matn_clean,
                sahabi_name=sahabi,
                has_isnad=has_isnad,
                chapter_ar=blk["chapter_ar"],
                verdict=verdict,
            )

            item = self.make_item(
                hadith_num=blk["num_str"],
                vol=blk["vol"],
                page_num=blk["page_num"],
                chapter_ar=blk["chapter_ar"],
                sahabi_name=sahabi,
                matn_original=matn_orig,
                grade_tier=verdict.grade_tier,
                grade_authenticated_by=verdict.grade_authenticated_by,
                grade_weakened_list=verdict.grade_weakened_list,
                grade_note_ar=verdict.grade_note_ar,
                narration_type=ntype,
                drop_reason=verdict.drop_reason,
                raw_footnote=verdict.raw_footnote,
            )
            if pending_leadins:
                for ld in pending_leadins:
                    ld["narration_type"] = ntype
                    item.internal_takhrij.append(ld)
                pending_leadins.clear()
            items.append(item)

        if pending_leadins and items:
            for ld in pending_leadins:
                ld["narration_type"] = items[-1].narration_type
                items[-1].internal_takhrij.append(ld)
            pending_leadins.clear()

        return items
