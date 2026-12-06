"""Isolated Stage A parser for Muwatta Imam Malik (turath_id=1699, Yahya al-Laythi / Abdul-Baqi).

Architectural & scholarly rules verified in A2 Structure Report:
  docs/reports/structure/07_1699_malik_structure_report.md
"""
from __future__ import annotations

from dataclasses import dataclass
import html
import re

from scripts.pipeline.base_parser import BaseBookParser, parse_arabic_int
from scripts.pipeline.book_gate_runner import register_parser
from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    ISNAD_LEAK_RE,
    clean_raw_markup,
    expand_islamic_ligatures,
    normalize_ar,
    strip_diacritics,
)
from scripts.pipeline.common_models import GradeTier, NarrationType, RawExtractedItem

# Exact count of printed numbered entries across all 61 Kutub in 1699.json
# (meta.indexes.number_max=256 is ONLY the max within a single Kitab because numbering resets per Kitab!)
EXPECTED_NUMBERED_ENTRIES_1699 = 1832

DIAC_CHAR_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u200B-\u200F\uFEFF]")
TITLE_SPAN_RE = re.compile(r'<span\s+data-type="title"([^>]*)>(.*?)</span>', re.DOTALL | re.IGNORECASE)
NUM_SPLIT_RE = re.compile(r"(?m)(?=^\s*[٠-٩0-9]{1,4}\s*[-–—]\s*)")
NUM_HEAD_RE = re.compile(r"^\s*([٠-٩0-9]{1,4})\s*[-–—]\s*(.*)$", re.DOTALL)
KITAB_NUM_RE = re.compile(r"^\s*([٠-٩0-9]{1,2})\s*[-–—]")

# Noise & Shamela digitization glitches discovered in A2
VOL1_INDEX_BRACKETS_RE = re.compile(r"(?:\s*(?:⦗[٠-٩0-9]+⦘|\[[٠-٩0-9]+\]))+\s*[-–—]?\s*$")
SHAMELA_HASH_AT_RE = re.compile(r"#([\u0621-\u065F\u0670]+)@[٠-٩0-9]+")
REPEATED_QUOTES_RE = re.compile(r'"{2,}')
QURAN_PLACEHOLDER_RE = re.compile(r"﴿[^﴾]*﴾")

# Inline bare heading on p1460: 'بَابُ مِيرَاثِ الْأَبِ وَالْأُمِّ مِنْ وَلَدِهِمَا قَالَ مَالِكٌ: ...'
INLINE_BARE_BAB_MALIK_RE = re.compile(
    r"^(ب[\u064B-\u065F]*ا[\u064B-\u065F]*ب[\u064B-\u065F]*\s+[^\n:«\"]{4,80}?)\s+"
    r"(ق[\u064B-\u065F]*ا[\u064B-\u065F]*ل[\u064B-\u065F]*\s+م[\u064B-\u065F]*ا[\u064B-\u065F]*ل[\u064B-\u065F]*ك[\u064B-\u065F]*\s*:.*)$",
    re.DOTALL,
)

# 'قال مالك' / 'قال يحيى: قال مالك' immediately followed by an isnad link is a NARRATION, NOT Malik's own opinion!
MALIK_ISNAD_OPENER_RE = re.compile(
    r"^(?:و\s*)?(?:قال\s+يحيي\s*[:,،]?\s*)?قال\s+مالك\s*[:,،]?\s*"
    r"(?:(?:و\s*)?(?:حدثن[اي]|اخبرن[اي]|بلغني|انه\s+(?:قد\s+)?بلغه|ان\s+بلغه|انه\s+(?:قد\s+)?بلغها)|عن\s+)"
)

# Standalone Imam Malik fiqh / legal-opinion openers (maqtu)
PURE_MALIK_FIQH_RE = re.compile(
    r"^(?:و\s*)?(?:"
    r"(?:قال|حدثن[اي])\s+يحيي\s*[:,،]?\s*(?:و\s*)?(?:قال\s+مالك|سمعت\s+مالكا|سيل\s+مالك)|"
    r"(?:قال|سيل)\s+مالك\b|"
    r"(?:«\s*)?(?:و?حدثني\s+(?:يحيي\s*[،,]?\s*)?(?:عن\s+)?)?مالك\s*(?:»)?\s*[،,]?\s*(?:قال\s*:\s*)?(?:«|\"|\s)*"
    r"(?:الامر|السنه|احسن\s+ما\s+سمعت|ان\s+احسن\s+ما\s+سمعت|انه\s+(?:ادرك|سمع\s+(?:بعض\s+)?اهل\s+العلم)|ليس\s+علي\s+الرجل)|"
    r"انه\s+قال\s*:\s*«?\s*من\s+قدم\s+مكه"  # p1214 #204 Malik continuation after Bab 295 heading
    r")"
)

# Strip leading 'حدثني يحيى، قال مالك:' / 'قال يحيى: سمعت مالكا يقول:' / 'قال مالك:' on pure Malik maqtu blocks
STRIP_MALIK_PREFIX_UNVOC_RE = re.compile(
    r"^(?:و\s*)?(?:"
    r"(?:(?:قال|حدثن[اي])\s+يحيي\s*[:,،]?\s*)?(?:و\s*)?(?:سمعت\s+مالكا\s+يقول|قال\s+مالك)(?:\s*[:,،\.])?|"
    r"(?:«\s*)?(?:و?حدثني\s+(?:يحيي\s*[،,]?\s*)?(?:عن\s+)?)?مالك\s*(?:»)?\s*[،,]?\s*(?:قال\s*:\s*)?|"
    r"انه\s+قال\s*:"
    r")\s*"
)

# Trailing Imam Malik commentary appended after a hadith/athar
TRAILING_MALIK_RE = re.compile(
    r"(?:قال\s+يحيي\s*[:,،]?\s*(?:و\s*)?(?:قال\s+مالك|سمعت\s+مالكا|سيل\s+مالك)|"
    r"(?:و\s*)?(?:قال|سيل)\s+مالك\b|"
    r"(?:و\s*)?سمعت\s+مالكا\s+يقول)"
)
STANDALONE_MALIK_QUESTION_RE = re.compile(
    r"^(?:و\s*)?(?:قال\s+يحيي\s*[:,،]?\s*)?(?:و\s*)?سيل\s+مالك\b"
)

# Standalone unnumbered non-Malik narration openers (distinguish new entries from mid-sentence continuations)
STANDALONE_OPENER_UNVOC_RE = re.compile(
    r"^(?:«\s*)?(?:و\s*)?(?:"
    r"حدثن[اي]|اخبرن[اي]|عن\s+مالك|"
    r"قال\s+(?:يحيي|مالك|ابو\s+عبيد|القاسم|ابن\s+شهاب|عروه|عبد\s+الله|سعيد)|"
    r"قالت\s+(?:زينب|عايشه|عمره)|"
    r"سيل\s+مالك|"
    r"وقد\s+(?:امر|قال)|"
    r"وانه\s+بلغني"
    r")\b"
)

# Honorific appositives referencing the Prophet ﷺ that do NOT make a Sahabi/Tabi'i ruling prophetic!
NON_PROPHETIC_APPOSITIVE_RE = re.compile(
    r"(?:زوج[ي]?\s+(?:النبي|رسول\s+الله)|ازواج\s+(?:النبي|رسول\s+الله)|"
    r"صاحب\s+(?:النبي|رسول\s+الله)|اصحاب\s+(?:النبي|رسول\s+الله)|"
    r"مولي\s+(?:النبي|رسول\s+الله)|موالي\s+(?:النبي|رسول\s+الله)|"
    r"خادم\s+(?:النبي|رسول\s+الله)|موذن\s+(?:النبي|رسول\s+الله)|"
    r"ابنه\s+رسول\s+الله|بنات\s+رسول\s+الله|عم\s+رسول\s+الله|عمه\s+رسول\s+الله|"
    r"امراه\s+النبي|نسوه\s+النبي|قبور\s+انبيايهم|ابراهيم\s*ﷺ|ابراهيم\s+صلي\s+الله|"
    r"بمد\s+النبي|مد\s+النبي|صاع\s+النبي|بصاع\s+النبي|مسجد\s+النبي|مسجد\s+رسول\s+الله|"
    r"قبر\s+(?:النبي|رسول\s+الله)|منبر\s+(?:النبي|رسول\s+الله)|دار\s+رسول\s+الله|"
    r"بعد\s+وفاه\s+رسول\s+الله|بعد\s+النبي|بعد\s+رسول\s+الله|توفي\s+رسول\s+الله|"
    r"وفاه\s+رسول\s+الله|مات\s+رسول\s+الله|قبض\s+رسول\s+الله|خلفه\s+رسول\s+الله|"
    r"استخلف\s+ابو\s+بكر|علي\s+عهد\s+(?:ابي\s+بكر|عمر|عثمان))\s*(?:ﷺ|صلي\s+الله\s+عليه\s+وسلم)?"
)
PROPHET_SIGNAL_RE = re.compile(
    r"(?:رسول\s+الله|النبي\s*(?:ﷺ|صلي\s+الله|قال|كان|نهي|امر|صلي|قضي|بعث|توضا|غزا|خرج|دخل|سيل|سئل|اتي|خطب|جمع|افطر|صام|حج|اعتمر|طاف|احرم|مسح|فرض|رخص|لعن|اذن|اعطي|قسم|نزل|مات|قبض|توفي)|"
    r"(?:ان|عن)\s+النبي\b|نبي\s+الله\s*ﷺ|فقال\s*ﷺ|قال\s*ﷺ)"
)

# Genuine Hadith Qudsi patterns (checked AFTER replacing Quranic ﴿...﴾ with __QURAN__!)
QUDSI_UNVOC_RE = re.compile(
    r"(?:"
    r"\bقال\s+الله\s+(?:تبارك\s+وتعالي|عز\s+وجل|تعالي)\s*[:«\"]?\s*(?!__QURAN__)(?!في\s+كتابه)(?:اذا|قسمت|وجبت|انا|كل|يا\s+عبادي|من\s+عادي)|"
    r"\bان\s+الله\s+(?:تبارك\s+وتعالي|عز\s+وجل|تعالي)\s+يقول\s+(?:يوم\s+القيامه)?\s*[:«\"]?\s*(?!__QURAN__)|"
    r"\bينزل\s+ربنا\s+(?:تبارك\s+وتعالي\s+)?كل\s+ليله\b|"
    r"\bماذا\s+قال\s+ربكم\b|"
    r"\bفالصيام\s+لي\s+وانا\s+اجزي\s+به\b|"
    r"\bقسمت\s+الصلاه\s+بيني\s+وبين\s+عبدي\b|"
    r"\bوجبت\s+محبتي\s+للمتحابين\b|"
    r"\bاين\s+المتحابون\s+(?:لجلالي|بجلالي)\b|"
    r"\bاذا\s+احب\s+عبدي\s+لقايي\b"
    r")"
)

# Balagh formula in the ISNAD opening (includes 'أنه قد بلغه' as on p2336 47/8!)
ISNAD_BALAGH_RE = re.compile(
    r"(?:انه\s+(?:قد\s+)?بلغه|انها\s+(?:قد\s+)?بلغها|انه\s+(?:قد\s+)?بلغها|ان\s+(?:قد\s+)?بلغه|بلغني|وبلغني|وانه\s+بلغني)"
)

# Ref-only stub endings (pure chain referring back to previous hadith/athar)
REF_STUB_END_RE = re.compile(
    r"(?:مثل\s+ذلك|بمثل\s+ذلك|بمثله|مثله|نحوه|نحو\s+ذلك|"
    r"مثل\s+قول\s+(?:عايشه|عمر|ابن\s+عمر|سعيد|زيد|علي|ابي\s+بكر)(?:\s+رضي\s+الله\s+(?:تعالي\s+)?عن(?:ه|ها|هما|هم))?|"
    r"نحو\s+حديث\s+\S+(?:\s+\S+)?)\s*[\.\"\'»]*$"
)

# Comprehensive Sahabah dictionary for Muwatta Malik (normalized: ة->ه, ئ->ي, ى->ي, أ/إ/آ->ا)
SAHABAH_RE = re.compile(
    r"^(?:"
    r"اب[وي]\s+بكر(?:\s+الصديق)?(?!\s+بن\s+(?:عبد\s+الرحمن|محمد|عمرو|عمر|حزم|سليمان|نافع))|"
    r"عمر(?:\s+بن\s+الخطاب|\s+بن\s+ابي\s+سلمه)?(?!\s+بن\s+(?:عبد\s+العزيز|كثير|عبد\s+الله|نافع|حسين|حكم|قتاده|عبيد\s+الله))|"
    r"عثمان(?:\s+بن\s+عفان|\s+بن\s+مظعون|\s+بن\s+ابي\s+العاص|\s+بن\s+حنيف)?(?!\s+بن\s+(?:عبد\s+الرحمن|اسحاق|ابي\s+سليمان|حفص))|"
    r"علي(?:\s+بن\s+ابي\s+طالب)?(?!\s+بن\s+(?:حسين|الحسين|عبد\s+الرحمن|يحيي))|"
    r"عبد\s+الله\s+ا?بن\s+(?:عمر(?!\s+بن\s+عبد)|عمرو|عباس|مسعود|الزبير|زيد|انيس|ابي\s+اوفي|مغفل|سلام|السايب|بحينه|مالك\s+بن\s+بحينه|جعفر|رواحه|حذافه|عامر\s+بن\s+ربيعه|قيس|ارقم|الارقم|عتيك|سعد|ثعلبه|مكمل|خباب|مطيع|سريع|ابي\s+حدرد|عتبه)|"
    r"ابن\s+(?:عمر|عباس|مسعود|الزبير|عمرو|بحينه|ام\s+مكتوم)|"
    r"عايشه(?!\s+بنت\s+(?:طلحه|سعد|قدامه))|ام\s+المومنين|"
    r"حفصه|ام\s+سلمه|ام\s+حبيبه|ميمونه|سوده(?!\s+بنت\s+عبد\s+الله)|صفيه\s+بنت\s+حيي|زينب\s+بنت\s+جحش|جويريه|"
    r"اب[وي]\s+(?:هريره|سعيد\s+الخدري|سعيد\s+بن\s+المعلي|ايوب|الدرداء|ذر|موسي|قتاده|طلحه|امامه|بكره|برزه|عبيده|رافع|حميد|جهم|ثعلبه|بصره|جحيفه|سفيان(?!\s+مولي)|شريح|واقد|اليسر|لبابه|محذوره|مالك\s+الاشعري|سلمه\s+بن\s+عبد\s+الاسد|مسعود|الطفيل|بشير|مرثد|جبيره|الاسود(?!\s+محمد)|عمير|ضمره|صرمه|اسيد|خزامه|حبه|سنان|حذيفه|مريم|برده\s+بن\s+نيار|سعيد\b(?!\s+المقبري))|"
    r"ابي\s+بن\s+(?:كعب|عماره)|"
    r"انس(?:\s+بن\s+مالك)?|جابر(?:\s+بن\s+عبد\s+الله|\s+بن\s+عتيك|\s+بن\s+سمره)?|"
    r"زيد\s+بن\s+(?:ثابت|خالد|ارقم|حارثه|سعنه|سهل)|"
    r"سعد\s+بن\s+(?:ابي\s+وقاص|عباده|مالك|معاذ|الربيع|اسحاق)|"
    r"سعيد\s+بن\s+(?:زيد|العاص|يربوع)|"
    r"سهل\s+بن\s+(?:سعد|حنيف|ابي\s+حثمه)|"
    r"الزبير(?:\s+بن\s+العوام)?(?!\s+بن\s+عبد\s+الرحمن)|"
    r"طلحه(?:\s+بن\s+عبيد\s+الله)?(?!\s+بن\s+(?:كريز|عبد\s+الله\s+بن\s+عوف))|"
    r"عبد\s+الرحمن\s+بن\s+(?:عوف|ابزي|ازهر|حاطب|سمره|سنه|كعب|يعمر|معاذ|محيريز)|"
    r"معاذ(?:\s+بن\s+جبل|\s+بن\s+عفراء)?|معاويه(?:\s+بن\s+ابي\s+سفيان|\s+بن\s+الحكم)?(?!\s+بن\s+عبد\s+الله)|"
    r"المغيره(?:\s+بن\s+شعبه)?(?!\s+بن\s+ابي\s+برده)|حذيفه(?:\s+بن\s+اليمان)?|عمار(?:\s+بن\s+ياسر)?|بلال(?:\s+بن\s+الحارث)?|"
    r"سلمان(?:\s+الفارسي)?|البراء(?:\s+بن\s+عازب|\s+بن\s+معرور)?|سمره(?:\s+بن\s+جندب)?|"
    r"سلمه\s+بن\s+(?:الاكوع|المحبق|صخر)|عمرو\s+بن\s+(?:العاص|اميه|حزم|سلمه|عوف|الحارث)|"
    r"اسامه\s+بن\s+زيد|اسماء\s+بنت\s+(?:ابي\s+بكر|عميس|يزيد)|فاطمه\s+بنت\s+(?:قيس|رسول\s+الله|ابي\s+حبيش)|"
    r"ام\s+(?:عطيه|الفضل|قيس|هاني|حرام|سليم|شريك|مبشر|الدار|الدرداء|ايمن|بجيد|بنت\s+محصن|مكتوم|معبد|الطفيل|الزبير|حكيم\s+بنت\s+الحارث|خالد|العلاء|منذر)|"
    r"كعب\s+بن\s+(?:عجره|مالك|عمرو)|رافع\s+بن\s+(?:خديج|مالك)|جبير\s+بن\s+مطعم|حكيم\s+بن\s+حزام|"
    r"خالد\s+بن\s+الوليد|العباس\s+بن\s+عبد\s+المطلب|الفضل\s+بن\s+عباس|الحسن\s+بن\s+علي|الحسين\s+بن\s+علي|"
    r"السايب\s+بن\s+(?:يزيد|خلاد)|المسور\s+بن\s+مخرمه|محمود\s+بن\s+(?:لبيد|الربيع)|"
    r"سفيان\s+بن\s+(?:ابي\s+زهير|عبد\s+الله)|عتبان\s+بن\s+مالك|عامر\s+بن\s+ربيعه|عقبه\s+بن\s+(?:عامر|الحارث)|"
    r"عوف\s+بن\s+مالك|مالك\s+بن\s+الحويرث|عاصم\s+بن\s+عدي|"
    r"النعمان\s+بن\s+(?:بشير|مقرن)|النواس\s+بن\s+سمعان|وايل\s+بن\s+حجر|واثله|يعلي\s+بن\s+اميه|"
    r"المقداد|صهيب|شداد\s+بن\s+اوس|جرير\s+بن\s+عبد\s+الله|عدي\s+بن\s+حاتم|قيس\s+بن\s+سعد|"
    r"خوات\s+بن\s+جبير|خزيمه\s+بن\s+ثابت|خفاف\s+بن\s+ايماء|حاطب\s+بن\s+ابي\s+بلتعه|حسان\s+بن\s+ثابت|"
    r"حويطب\s+بن\s+عبد\s+العزي|اسيد\s+بن\s+حضير|سويد\s+بن\s+النعمان|محمد\s+بن\s+مسلمه|مجمع\s+بن\s+جاريه|"
    r"معيقيب|قدامه\s+بن\s+مظعون|محجن|عمير\s+بن\s+سلمه|عباده\s+بن\s+الصامت|واسع\s+بن\s+حبان|"
    r"بسره\s+بنت\s+صفوان|سبيعه\s+الاسلميه|خوله\s+بنت\s+حكيم|الربيع\s+بنت\s+معوذ|جدامه\s+بنت\s+وهب|"
    r"حبيبه\s+بنت\s+سهل|الفريعه\s+بنت\s+مالك|ضباعه|لبابه|اميمه|ليلي\s+بنت\s+قانف|الشفا|مليكه|"
    r"خنساء\s+بنت\s+خدام|فضاله\s+بن\s+عبيد|عاتكه\s+بنت\s+زيد|"
    r"الشريد|جندب|حمله\s+بن\s+مالك|محيصه|حويصه|ركانه|خارجه\s+بن\s+حذافه|الاشعث\s+بن\s+قيس|"
    r"هاشم\s+بن\s+عتبه|البهزي|المطلب\s+بن\s+ابي\s+وداعه|سراقه\s+بن\s+مالك|عكاشه|عمرو\s+بن\s+سراق|"
    r"رفاعه\s+بن\s+رافع|حمزه\s+بن\s+عمرو|الصعب\s+بن\s+جثامه|الضحاك\s+بن\s+(?:سفيان|قيس)|"
    r"البياضي|فروه\s+بن\s+عمرو|صفوان\s+بن\s+اميه|عمران\s+بن\s+حصين|بشير\s+بن\s+سعد|"
    r"ثابت\s+بن\s+(?:الضحاك|قيس|وديعه)|هبار\s+بن\s+الاسود|الحارث\s+بن\s+هشام|عويمر\s+(?:العجلاني|بن\s+اشقر)|"
    r"ابا\s+(?:هريره|بكر(?!\s+بن)|سعيد|ايوب|الدرداء|ذر|موسي|قتاده|طلحه|امامه|بكره|برزه|عبيده|رافع|حميد|مسعود|شريح|واقد|اليسر|سفيان(?!\s+مولي)|جهم|ثعلبه|لبابه|بشير|حذيفه|برده\s+بن\s+نيار)|"
    r"بشر\s+بن\s+سحيم|زفر\s+بن\s+اوس|عبيد\s+الله\s+بن\s+عدي|"
    r"رجل\s+من\s+اصحاب\s+(?:رسول\s+الله|النبي)|بعض\s+اصحاب\s+(?:رسول\s+الله|النبي)|عمن\s+صلي\s+مع\s+رسول\s+الله"
    r")\b"
)

# Known Madinan & Hijazi Tabi'in in Muwatta (whose direct narration from Prophet ﷺ without a Sahabi is MURSAL -> muallaq!)
TABIIN_RE = re.compile(
    r"^(?:"
    r"سعيد\s+بن\s+(?:المسيب|جبير|ابي\s+سعيد|ابي\s+هند|يسار|عمرو|عبد\s+الرحمن|سلمه)|"
    r"عطاء\s+بن\s+(?:يسار|ابي\s+رباح|عبد\s+الله\s+الخراساني|ابي\s+مسلم)|"
    r"ابن\s+(?:شهاب|محيريز|السباق|وعله)|محمد\s+بن\s+مسلم\s+بن\s+شهاب|الزهري|"
    r"يحيي\s+بن\s+(?:سعيد|عبد\s+الرحمن|عماره|يحيي)|"
    r"زيد\s+بن\s+اسلم|اسلم(?:\s+مولي\s+عمر)?|"
    r"سليمان\s+بن\s+(?:يسار|سحيم)|القاسم\s+بن\s+محمد|سالم(?:\s+بن\s+عبد\s+الله)?|"
    r"عروه(?:\s+بن\s+الزبير)?|هشام\s+بن\s+عروه|"
    r"نافع(?!\s+بن\s+(?:عتبه|الحارث))|عبد\s+الله\s+بن\s+دينار|سمي|صفوان\s+بن\s+سليم|"
    r"ربيعه(?:\s+بن\s+ابي\s+عبد\s+الرحمن)?|اب[وي]\s+الزناد|عبد\s+الله\s+بن\s+ذكوان|"
    r"عمر\s+بن\s+(?:عبد\s+العزيز|عبيد\s+الله)|مروان\s+بن\s+الحكم|ابان\s+بن\s+عثمان|"
    r"عبد\s+الرحمن\s+بن\s+(?:القاسم|هرمز|المجبر|ابي\s+عمره|المسور|حرمله|سعد|ابي\s+بكر|بجيد|يعقوب|دلاف)|"
    r"اب[وي]\s+(?:سلمه\s+بن\s+عبد\s+الرحمن|بكر\s+بن\s+(?:عبد\s+الرحمن|محمد|حزم|عمر|سليمان|نافع)|النضر|صالح|حازم|الزبير|ادريس|جعفر|عبيد|سعيد\s+المقبري|سهيل|الاسود\s+محمد|غطفان|الحباب|الوليد|مره|السايب|يونس|المثني|نعيم|الرجال|اسماء|سفيان\s+مولي)|"
    r"ابا\s+(?:السايب|الحباب|سلمه\s+بن\s+عبد\s+الرحمن|بكر\s+بن\s+عبد\s+الرحمن|الزناد|النضر|ادريس|يونس|اسماء|مره)|"
    r"عبيد\s+الله\s+بن\s+(?:عبد\s+الله\s+بن\s+عتبه|ابي\s+رافع|عمر\s+العمري|الاسود\s+الخولاني)|"
    r"عمره(?:\s+بنت\s+(?:عبد\s+الرحمن|حزم))?|صفيه\s+بنت\s+ابي\s+عبيد|فاطمه\s+بنت\s+المنذر|(?:خالتها\s+)?كبشه(?:\s+بنت\s+كعب)?|زينب\s+بنت\s+(?:ابي\s+سلمه|كعب)|مرجانه|ام\s+محمد\s+بن\s+زيد|سايبه\s+مولاه|سوده\s+بنت\s+عبد\s+الله|"
    r"محمد\s+بن\s+(?:المنكدر|يحيي\s+بن\s+حبان|عمرو\s+بن\s+عطاء|عمرو\s+بن\s+حلحله|عماره|ابراهيم|ابي\s+بكر|عبد\s+الرحمن|عبد\s+الله\s+بن\s+الحارث|عبد\s+الله\s+القاري|جبير|سعد|علي|سيرين|كعب|عقبه)|"
    r"علي\s+بن\s+(?:حسين|الحسين|عبد\s+الرحمن\s+المعاوي)|جعفر\s+بن\s+محمد|عمرو\s+بن\s+(?:شعيب|دينار|يحيي|مسلم|سليم|عبد\s+الله\s+بن\s+كعب)|"
    r"عكرمه|مجاهد|طاوس|الحسن\s+البصري|ابراهيم\s+النخعي|الشعبي|مكحول|قتاده|الاعرج|"
    r"عبد\s+الله\s+بن\s+(?:ابي\s+بكر|ابي\s+طلحه|ابي\s+مليكه|الفضل|عبد\s+الرحمن|عبد\s+الله\s+بن\s+(?:عمر|جابر)|يزيد|محيريز|الصنابحي|واقد|رافع)|"
    r"رافع\s+بن\s+اسحق|عتيك\s+بن\s+الحارث|زيدا?\s+اب[اوي]\s+عياش|سنين\s+ابي\s+جميله|المغيره\s+بن\s+ابي\s+برده|"
    r"عبد\s+الله\s+الصنابحي|اب[وي]\s+عبد\s+الرحمن\s+الصنابحي|الصنابحي|"
    r"طلحه\s+بن\s+(?:عبيد\s+الله\s+بن\s+كريز|عبد\s+الله\s+بن\s+عوف)|بسر\s+بن\s+سعيد|داود\s+بن\s+الحصين|"
    r"حميد\s+بن\s+(?:عبد\s+الرحمن|قيس|نافع|الطويل)|خارجه\s+بن\s+زيد|ثور\s+بن\s+زيد|"
    r"اسحاق\s+بن\s+عبد\s+الله|المطلب\s+بن\s+عبد\s+الله|قبيصه\s+بن\s+ذويب|يزيد\s+بن\s+(?:رومان|عبد\s+الله|خصيفه|ابي\s+حبيب|طلحه\s+بن\s+ركانه)|"
    r"سهيل\s+بن\s+ابي\s+صالح|شريك\s+بن\s+عبد\s+الله|صالح\s+بن\s+(?:كيسان|خوات)|موسي\s+بن\s+(?:عقبه|ميسره)|"
    r"مسلم\s+بن\s+ابي\s+مريم|معبد\s+بن\s+كعب|القعقاع\s+بن\s+حكيم|ضمره\s+بن\s+سعيد|زياد\s+بن\s+سعد|"
    r"مالك(?:\s+بن\s+انس|\s+بن\s+ابي\s+عامر)?|اهل\s+العلم|بعض\s+اهل\s+العلم|غير\s+واحد|من\s+يثق\s+به|"
    r"نفيع|عطيه|عباد\s+بن\s+(?:تميم|عبد\s+الله)|عاصم\s+بن\s+عمر|علقمه|الوليد\s+بن\s+عبد\s+الملك|عبد\s+الملك\s+بن\s+مروان|"
    r"عبيد\s+بن\s+(?:السباق|حنين|جريج)|نبيه\s+بن\s+وهب|بشير\s+بن\s+يسار|عمران\s+الانصاري|اسماعيل\s+بن\s+ابي\s+حكيم|"
    r"النعمان\s+بن\s+مره|حرام\s+بن\s+سعد|حمران|الزبير\s+بن\s+عبد\s+الرحمن|معاويه\s+بن\s+عبد\s+الله|"
    r"العلاء\s+بن\s+عبد\s+الرحمن|يحنس|رافع\s+بن\s+اسحاق|وهب\s+بن\s+كيسان|كثير\s+بن\s+فرقد|"
    r"عايشه\s+بنت\s+طلحه|ام\s+ولد|زبراء|مولاه|"
    r"رجل\s+من\s+(?:بني|اهل|قريش|الانصار)|ايوب\s+بن\s+ابي\s+تميمه"
    r")\b"
)

# Family-chain relative resolution table: (child/nephew norm regex, relation) -> resolved parent/grandparent/uncle
FAMILY_RESOLVER: tuple[tuple[re.Pattern[str], str, str], ...] = (
    # Sahabah relatives
    (re.compile(r"(?:سالم|حمزه|عبيد\s+الله|عبد\s+الله|زيد|بلال)\s+بن\s+عبد\s+الله(?:\s+بن\s+عمر)?"), "اب", "عبد الله بن عمر"),
    (re.compile(r"عمرو\s+بن\s+شعيب"), "جد", "عبد الله بن عمرو بن العاص"),
    (re.compile(r"(?:عبد\s+الله|ثابت)\s+بن\s+ابي\s+قتاده"), "اب", "أبو قتادة الأنصاري"),
    (re.compile(r"(?:نافع|محمد)\s+بن\s+جبير(?:\s+بن\s+مطعم)?"), "اب", "جبير بن مطعم"),
    (re.compile(r"(?:عبد\s+الله|عبد\s+الرحمن|معبد|ابن)\s+(?:بن|ل)?كعب\s+بن\s+مالك"), "اب", "كعب بن مالك"),
    (re.compile(r"اب[وي]\s+امامه\s+بن\s+سهل"), "اب", "سهل بن حنيف"),
    (re.compile(r"زينب\s+بنت\s+ابي\s+سلمه"), "ام", "أم سلمة"),
    (re.compile(r"(?:عامر|مصعب|ابراهيم|عمر)\s+بن\s+سعد(?:\s+بن\s+ابي\s+وقاص)?"), "اب", "سعد بن أبي وقاص"),
    (re.compile(r"عباد\s+بن\s+تميم"), "عم", "عبد الله بن زيد بن عاصم"),
    (re.compile(r"محمد\s+بن\s+يحيي\s+بن\s+حبان"), "عم", "واسع بن حبان"),
    (re.compile(r"عبد\s+الله\s+بن\s+عامر\s+بن\s+ربيعه"), "اب", "عامر بن ربيعة"),
    (re.compile(r"بسر\s+بن\s+محجن"), "اب", "محجن بن الأدرع"),
    (re.compile(r"عايشه\s+بنت\s+قدامه"), "اب", "قدامة بن مظعون"),
    (re.compile(r"عبد\s+الله\s+بن\s+عبد\s+الله\s+بن\s+جابر\s+بن\s+عتيك"), "جد", "جابر بن عتيك"),
    (re.compile(r"(?:عبيد\s+الله|عبد\s+الله)\s+بن\s+ابي\s+رافع"), "اب", "أبو رافع"),
    (re.compile(r"عباده\s+بن\s+الوليد"), "جد", "عبادة بن الصامت"),
    (re.compile(r"(?:عبد\s+الرحمن\s+)?ا?بن\s+بجيد"), "جد", "أم بجيد الأنصارية"),
    (re.compile(r"عمرو\s+بن\s+معاذ\s+الاشهلي"), "جد", "أم بجيد (حواء بنت يزيد الأنصارية)"),
    (re.compile(r"المغيره\s+بن\s+عبد\s+الرحمن|عمر\s+بن\s+عبد\s+الرحمن\s+بن\s+عوف|اب[وي]\s+سلمه\s+بن\s+عبد\s+الرحمن"), "اب", "عبد الرحمن بن عوف"),
    (re.compile(r"عبد\s+الرحمن\s+بن\s+ابي\s+سعيد"), "اب", "أبو سعيد الخدري"),
    (re.compile(r"اسحاق\s+بن\s+عبد\s+الله\s+بن\s+ابي\s+طلحه"), "جد", "أم سليم"),
    (re.compile(r"موسي\s+بن\s+طلحه"), "اب", "طلحة بن عبيد الله"),
    (re.compile(r"سعد\s+بن\s+اسحاق\s+بن\s+كعب\s+بن\s+عجره"), "عم", "الفريعة بنت مالك"),
    (re.compile(r"عبد\s+الله\s+بن\s+سفيان|سفيان\s+بن\s+عبد\s+الله"), "جد", "سفيان بن عبد الله الثقفي"),
    (re.compile(r"اب[وي]\s+مليكه|اسحاق\s+بن\s+عبد\s+الله\s+بن\s+ابي\s+طلحه.*مليكه"), "جد", "مليكة"),
    (re.compile(r"عامر\s+بن\s+عبد\s+الله\s+بن\s+الزبير"), "اب", "عبد الله بن الزبير"),
    (re.compile(r"اب[اوي]\s+البداح\s+بن\s+عاصم"), "اب", "عاصم بن عدي"),
    (re.compile(r"سعيد\s+بن\s+عمرو.*سعد\s+بن\s+عباده"), "جد", "سعد بن عبادة"),
    # Tabi'in relatives
    (re.compile(r"هشام\s+بن\s+عروه"), "اب", "عروة بن الزبير"),
    (re.compile(r"زيد\s+بن\s+اسلم"), "اب", "أسلم مولى عمر"),
    (re.compile(r"سهيل\s+بن\s+ابي\s+صالح"), "اب", "أبو صالح السمان"),
    (re.compile(r"جعفر\s+بن\s+محمد"), "اب", "محمد بن علي الباقر"),
    (re.compile(r"(?:عبد\s+الله|محمد)\s+بن\s+ابي\s+بكر"), "اب", "أبو بكر بن محمد بن عمرو بن حزم"),
    (re.compile(r"عبد\s+الله\s+بن\s+ابي\s+بكر"), "عم", "عمرة بنت حزم"),
    (re.compile(r"اب[وي]\s+سهيل\s+بن\s+مالك"), "اب", "مالك بن أبي عامر"),
    (re.compile(r"عبد\s+الرحمن\s+بن\s+القاسم"), "اب", "القاسم بن محمد"),
    (re.compile(r"عمر\s+بن\s+نافع|اب[وي]\s+بكر\s+بن\s+نافع"), "اب", "نافع مولى ابن عمر"),
    (re.compile(r"سعيد\s+بن\s+ابي\s+سعيد\s+المقبري"), "اب", "أبو سعيد المقبري"),
    (re.compile(r"عمرو\s+بن\s+يحيي\s+المازني"), "اب", "يحيى بن عمارة"),
    (re.compile(r"اسماعيل\s+بن\s+محمد\s+بن\s+سعد"), "اب", "محمد بن سعد"),
    (re.compile(r"علقمه\s+بن\s+ابي\s+علقمه"), "ام", "مرجانة مولاة عائشة"),
    (re.compile(r"اب[وي]\s+الرجال|محمد\s+بن\s+عبد\s+الرحمن"), "ام", "عمرة بنت عبد الرحمن"),
    (re.compile(r"يحيي\s+بن\s+عبد\s+الرحمن\s+بن\s+حاطب"), "اب", "عبد الرحمن بن حاطب"),
    (re.compile(r"عمر\s+بن\s+كثير\s+بن\s+افلح"), "اب", "كثير بن أفلح"),
    (re.compile(r"عثمان\s+بن\s+عبد\s+الرحمن"), "اب", "عبد الرحمن التيمي"),
    (re.compile(r"معبد\s+بن\s+كعب|عبد\s+الله\s+بن\s+كعب"), "اخ", "عبد الله بن كعب"),
    (re.compile(r"العلاء\s+بن\s+عبد\s+الرحمن"), "اب", "عبد الرحمن بن يعقوب"),
    (re.compile(r"محمد\s+بن\s+زيد\s+بن\s+قنفذ"), "ام", "أم محمد بن زيد بن قنفذ"),
    (re.compile(r"محمد\s+بن\s+عمران\s+الانصاري"), "اب", "عمران الأنصاري"),
    (re.compile(r"عبد\s+الرحمن\s+بن\s+محمد.*القاري"), "اب", "محمد بن عبد الله القاري"),
    (re.compile(r"عمر\s+بن\s+عبد\s+الرحمن\s+بن\s+دلاف"), "اب", "عبد الرحمن بن دلاف"),
    (re.compile(r"محمد\s+بن\s+ابراهيم\s+بن\s+الحارث"), "اب", "إبراهيم بن الحارث التيمي"),
    (re.compile(r"ابني\s+محمد\s+بن\s+علي"), "اب", "محمد بن علي بن أبي طالب"),
)

# High-precision Sahabah mentions inside story/narrative Matns when the isnad ends at a Tabi'i narrator
# (allows optional Arabic 'ل' preposition prefix such as 'لعائشة', 'لعمر بن الخطاب', 'لعبد الله بن عمر')
STORY_SAHABI_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("أبو هريرة", re.compile(r"\bل?اب[اوي]\s+هريره\b")),
    ("عائشة", re.compile(r"\bل?عايشه\b(?!\s+بنت\s+(?:طلحه|سعد|قدامه))")),
    ("عبد الله بن عمر", re.compile(r"\bل?(?:عبد\s+الله\s+بن\s+عمر|ابن\s+عمر)\b")),
    ("عمر بن الخطاب", re.compile(r"\bل?عمر\s+بن\s+الخطاب\b")),
    ("أبو بكر الصديق", re.compile(r"\bل?اب[اوي]\s+بكر\s+الصديق\b|\bل?اب[اوي]\s+بكر\b(?!\s+بن\s+)")),
    ("عثمان بن عفان", re.compile(r"\bل?عثمان\s+بن\s+عفان\b")),
    ("علي بن أبي طالب", re.compile(r"\bل?علي\s+بن\s+ابي\s+طالب\b")),
    ("عبد الله بن عباس", re.compile(r"\bل?(?:عبد\s+الله\s+بن\s+عباس|ابن\s+عباس)\b")),
    ("أنس بن مالك", re.compile(r"\bل?انس\s+بن\s+مالك\b")),
    ("زيد بن ثابت", re.compile(r"\bل?زيد\s+بن\s+ثابت\b")),
    ("أم سلمة", re.compile(r"\bل?ام\s+سلمه\b")),
    ("حفصة", re.compile(r"\bل?حفصه\b")),
    ("أبو سعيد الخدري", re.compile(r"\bل?اب[اوي]\s+سعيد\s+الخدري\b|\bل?اب[اوي]\s+سعيد\b(?!\s+المقبري)")),
    ("أبو مسعود الأنصاري", re.compile(r"\bل?اب[اوي]\s+مسعود\s+الانصاري\b")),
    ("عبد الله بن زيد بن عاصم", re.compile(r"\bل?عبد\s+الله\s+بن\s+زيد\s+بن\s+عاصم\b")),
    ("معاذ بن جبل", re.compile(r"\bل?معاذ\s+بن\s+جبل\b")),
    ("أبو قتادة الأنصاري", re.compile(r"\bل?اب[اوي]\s+قتاده\b")),
    ("عبد الرحمن بن عوف", re.compile(r"\bل?عبد\s+الرحمن\s+بن\s+عوف\b")),
    ("أبو حميد الساعدي", re.compile(r"\bل?اب[اوي]\s+حميد\s+الساعدي\b")),
    ("سعد بن أبي وقاص", re.compile(r"\bل?سعد\s+بن\s+ابي\s+وقاص\b")),
    ("سعد بن عبادة", re.compile(r"\bل?سعد\s+بن\s+عباده\b")),
    ("النعمان بن بشير", re.compile(r"\bل?النعمان\s+بن\s+بشير\b")),
    ("عبادة بن الصامت", re.compile(r"\bل?عباده\s+بن\s+الصامت\b")),
    ("عبد الله بن مسعود", re.compile(r"\bل?(?:عبد\s+الله\s+بن\s+مسعود|ابن\s+مسعود)\b")),
    ("جابر بن عبد الله", re.compile(r"\bل?جابر\s+بن\s+عبد\s+الله\b")),
    ("أبو أيوب الأنصاري", re.compile(r"\bل?اب[اوي]\s+ايوب\b")),
    ("أبو الدرداء", re.compile(r"\bل?اب[اوي]\s+الدرداء\b")),
    ("أبو ذر", re.compile(r"\bل?اب[اوي]\s+ذر\b")),
    ("أبو موسى الأشعري", re.compile(r"\bل?اب[اوي]\s+موسي\s+الاشعري\b")),
    ("أم حبيبة", re.compile(r"\bل?ام\s+حبيبه\b")),
    ("زينب بنت جحش", re.compile(r"\bل?زينب\s+بنت\s+جحش\b")),
    ("ميمونة", re.compile(r"\bل?ميمونه\b")),
    ("سبيعة الأسلمية", re.compile(r"\bل?سبيعه\s+الاسلميه\b")),
    ("أم سليم", re.compile(r"\bل?ام\s+سليم\b")),
    ("عمر بن أبي سلمة", re.compile(r"\bل?عمر\s+بن\s+ابي\s+سلمه\b")),
    ("عبد الله بن عمرو بن العاص", re.compile(r"\bل?عبد\s+الله\s+بن\s+عمرو\s+بن\s+العاص\b")),
    ("الضحاك بن سفيان الكلابي", re.compile(r"\bل?الضحاك\s+بن\s+سفيان\b")),
    ("أبو طلحة", re.compile(r"\bل?اب[اوي]\s+طلحه\b")),
    ("أبو عبيدة بن الجراح", re.compile(r"\bل?اب[اوي]\s+عبيده\s+بن\s+الجراح\b")),
    ("عبد الله بن الزبير", re.compile(r"\bل?(?:عبد\s+الله\s+بن\s+الزبير|ابن\s+الزبير)\b")),
    ("سهل بن سعد", re.compile(r"\bل?سهل\s+بن\s+سعد\b")),
    ("كعب بن مالك", re.compile(r"\bل?كعب\s+بن\s+مالك\b")),
    ("رافع بن خديج", re.compile(r"\bل?رافع\s+بن\s+خديج\b")),
    ("أبي بن كعب", re.compile(r"\bل?ابي\s+بن\s+كعب\b")),
    ("المغيرة بن شعبة", re.compile(r"\bل?المغيره\s+بن\s+شعبه\b")),
    ("سلمان الفارسي", re.compile(r"\bل?سلمان\s+الفارسي\b")),
    ("الزبير بن العوام", re.compile(r"\bل?الزبير\s+بن\s+العوام\b")),
    ("طلحة بن عبيد الله", re.compile(r"\bل?طلحه\s+بن\s+عبيد\s+الله\b")),
    ("البراء بن عازب", re.compile(r"\bل?البراء\s+بن\s+عازب\b")),
    ("حذيفة بن اليمان", re.compile(r"\bل?حذيفه\b")),
    ("معاوية بن أبي سفيان", re.compile(r"\bل?معاويه\s+بن\s+ابي\s+سفيان\b")),
    ("أسماء بنت أبي بكر", re.compile(r"\bل?اسماء\s+بنت\s+ابي\s+بكر\b")),
    ("فاطمة بنت قيس", re.compile(r"\bل?فاطمه\s+بنت\s+قيس\b")),
    ("أم عطية", re.compile(r"\bل?ام\s+عطيه\b")),
    ("أم هانئ", re.compile(r"\bل?ام\s+هاني\b")),
    ("خولة بنت حكيم", re.compile(r"\bل?خوله\s+بنت\s+حكيم\b")),
    ("بلال", re.compile(r"\bل?بلال\b")),
    ("محيصة بن مسعود", re.compile(r"\bل?محيصه\s+بن\s+مسعود\b")),
    ("عبد الله بن جعفر", re.compile(r"\bل?عبد\s+الله\s+بن\s+جعفر\b")),
    ("الحسين بن علي", re.compile(r"\bل?(?:الحسين|حسين)\s+بن\s+علي\b")),
    ("جابر بن عتيك", re.compile(r"\bل?جابر\s+بن\s+عتيك\b")),
    ("عثمان بن أبي العاص", re.compile(r"\bل?عثمان\s+بن\s+ابي\s+العاص\b")),
)


def _is_sahabi(name: str) -> bool:
    if not name:
        return False
    nm = normalize_ar(name)
    if TABIIN_RE.match(nm):
        return False
    return bool(SAHABAH_RE.match(nm))


def _is_tabii(name: str) -> bool:
    if not name:
        return False
    nm = normalize_ar(name)
    return bool(TABIIN_RE.match(nm))


def _is_unresolved_relative(name: str) -> bool:
    if not name:
        return False
    return bool(re.match(r"^(?:ابيه|اباه|ابيهما|ابي|امه|امها|امي|جده|جدته|عمه|عمته|اخيه)$", normalize_ar(name)))


def _find_story_sahabi(matn_text: str) -> str:
    """Detect an authoritative Sahabi named inside the opening of a Tabi'i narrative Matn."""
    # Check first ~340 chars (excluding honorific appositives like 'مولى عائشة' / 'كاتب X')
    unv = strip_diacritics(matn_text[:340]).translate(ARABIC_CHAR_MAP)
    unv = re.sub(r"\b(?:مولي|مولاه|كاتب|غلام|ام\s+ولد\s+ل)\s+(?:ال\s+)?\S+(?:\s+بن\s+\S+){0,2}", " ", unv)
    norm_win = normalize_ar(unv)
    best_pos = 10**9
    best_name = ""
    for canon, pat in STORY_SAHABI_PATTERNS:
        m = pat.search(norm_win)
        if m and m.start() < best_pos:
            best_pos = m.start()
            best_name = canon
    return best_name


def _resolve_relative_speaker(isnad_prefix_unvoc: str, raw_speaker: str) -> str:
    """Resolve 'أبيه' / 'أبيهما' / 'أمه' / 'أمي' / 'جده' / 'جدته' / 'عمه' / 'عمته' using preceding narrator."""
    # Never misinterpret a known Sahabi/Tabi'i kunyah (e.g. 'أبي هريرة', 'أم سلمة', 'أبي بكر') as a relative!
    if _is_sahabi(raw_speaker) or _is_tabii(raw_speaker):
        return raw_speaker
    sn = normalize_ar(raw_speaker)
    rel_key = None
    if re.match(r"^(?:(?:ابيه|اباه|ابيهما)(?:\s+.+)?|ابي)$", sn):
        # Handle 'أبيه عبد الله بن عمر' / 'أباه القاسم بن محمد' / 'أبيه محجن' directly!
        tail = re.sub(r"^(?:أَ?بِ?يهِ?مَ?ا?|أَ?بَ?اهُ?|أَ?بِ?ي|ابيهما|ابيه|اباه|ابي)\s*", "", raw_speaker).strip()
        tail = re.sub(r"\s*كَ?ثِ?يرً?ا\s*$", "", tail).strip()
        if tail and (_is_sahabi(tail) or _is_tabii(tail)):
            return tail
        rel_key = "اب"
    elif re.match(r"^(?:(?:امه|امها|امي)(?:\s+.+)?)$", sn):
        tail = re.sub(r"^(?:أُ?مِّ?هِ?|أُ?مِّ?هَ?ا|أُ?مَّ?هُ?|أُ?مِّ?ي|امه|امها|امي)\s*", "", raw_speaker).strip()
        if tail and (_is_sahabi(tail) or _is_tabii(tail)):
            return tail
        rel_key = "ام"
    elif re.match(r"^(?:جده|جدته)(?:\s+.+)?$", sn):
        tail = re.sub(r"^(?:جَ?دِّ?هِ?|جَ?دَّ?تِ?هِ?|جَ?دَّ?تَ?هُ?|جده|جدته)\s*", "", raw_speaker).strip()
        if tail and (_is_sahabi(tail) or _is_tabii(tail)):
            return tail
        rel_key = "جد"
    elif re.match(r"^(?:عمه|عمته)(?:\s+.+)?$", sn):
        tail = re.sub(r"^(?:عَ?مِّ?هِ?|عَ?مَّ?تِ?هِ?|عمه|عمته)\s*", "", raw_speaker).strip()
        if tail and (_is_sahabi(tail) or _is_tabii(tail)):
            return tail
        rel_key = "عم"
    if not rel_key:
        return raw_speaker

    pre_norm = normalize_ar(isnad_prefix_unvoc)
    for pat, rk, resolved in FAMILY_RESOLVER:
        if rk == rel_key and pat.search(pre_norm):
            return resolved
    return raw_speaker


def _clean_speaker(name: str) -> str:
    s = clean_raw_markup(name, preserve_newlines=False)
    s = re.sub(r"[\uFD40-\uFDFF]", "", s)
    s = re.sub(r"\s*رض[يى]\s+الله\s+(?:تعال[ىي]\s+)?عن(?:ه|ها|هما|هم|هن)\s*", "", s)
    s = re.sub(
        r"\s+(?:زوج[ي]?\s+النبي|أُمِّ?\s+الْمُؤْمِنِينَ|ام\s+المؤمنين|صاحب\s+رسول\s+الله|"
        r"امْرَأَةِ?\s+عُمَرَ|وَهِيَ\s+أُخْتُ|وَكَانَ\s+مِنْ\s+أَصْحَابِ|وَهُوَ\s+).*$",
        "",
        s,
    )
    s = re.sub(r"\s+", " ", s).strip(" ،,:؛.-ـ«»\"'()[]")
    # Strip leading prepositions/verbs that occasionally cling
    s = re.sub(
        r"^(?:عَ?نْ?|أَ?نَّ?|أَ?نَّ?هُ|أَ?نَّ?هَا|سَ?مِ?عْ?تُ?|سَ?مِ?عَ?|قَ?ا?لَ?تْ?|قَ?ا?لَ?)\s+",
        "",
        s,
    ).strip(" ،,:؛.-ـ")
    # Strip trailing pronouns/verbs/adverbs ('أنه' / 'أخبره' / 'حدثه' / 'يقول' / 'كثيرا' / 'قد')
    s = re.sub(
        r"\s+(?:أَ?نَّ?هُمَا|أَ?نَّ?هُمْ|أَ?نَّ?هُ|أَ?نَّ?هَا|أَ?خْ?بَ?رَ?هُ|أَ?خْ?بَ?رَ?تْ?هُ|حَ?دَّ?ثَ?هُ|حَ?دَّ?ثَ?تْ?هُ|"
        r"يَ?قُ?ولُ?|تَ?قُ?ولُ?|قَ?ا?لَ?تْ?|قَ?ا?لَ?|كَ?ثِ?يرً?ا|قَ?دْ?|وَ?كَ?ا?نَ?|عَ?ا?مَ?)\s*$",
        "",
        s,
    ).strip(" ،,:؛.-ـ")
    s = re.sub(r"\s+(?:عن|أن|أَنَّ)\s+(?:النَّ?بِ?يِّ?|رَ?سُ?ولِ?\s+اللَّ?هِ?).*$", "", s).strip(" ،,:؛.-ـ")
    if " عن " in strip_diacritics(s):
        parts = re.split(r"\s+ع[\u064B-\u065F]*ن[\u064B-\u065F]*\s+", s)
        tail = parts[-1].strip(" ،,:؛.-ـ")
        tail_norm = normalize_ar(tail)
        if tail and not re.match(r"^(?:ابيه|ابيهما|امه|جده|جدته|عمه|عمته|خاله|خالته|هذا)$", tail_norm):
            s = tail
    sn = normalize_ar(s)
    if not sn or len(sn) < 2:
        return ""
    # Reject 'أمة' (slave-girl, spelled with ة — distinct from 'أمه' = his mother with ه!)
    if strip_diacritics(s).strip() in {"أمة", "امة"}:
        return ""
    # Reject non-narrator words/clauses (prefix-checked so compound non-names like 'نكاح الأم' or 'رسول الله - وأحدهما' are rejected!)
    if re.match(
        r"^(?:النبي|رسول\s+الله|نبي\s+الله|الله|ذلك|هذا|شيء|الناس|الصلاه|الزكاه|الحج|الصيام|"
        r"الوضوء|الغسل|الطعام|البيع|النكاح|نكاح|الطلاق|الرجل|صكوكا|حديث\s+|عاملا\s+|نصرانيا\s+|قوم\s+|"
        r"رجلا|رجل\b(?!\s+من\s+اصحاب)|امراه|امراتين|"
        r"اعرابيا|ناسا|رجلين|سايلا|مخنثا|جاريه|خياطا|مسكينه|الوباء|الازار|التلبيه|التوراه|"
        r"قوله|له|لها|انه|انها|ما|لا|من\b(?!\s+يثق)|قال|قالت|في\s+الكتاب|اذن|اجلس|تهلكوا|شاء)\b",
        sn,
    ):
        return ""
    return s[:80]


def _map_clean_pos_to_orig(orig: str, clean_idx: int, *, include_diac: bool = False) -> int:
    cpos = 0
    i = 0
    n = len(orig)
    while i < n and cpos < clean_idx:
        if not DIAC_CHAR_RE.match(orig[i]):
            cpos += 1
        i += 1
    if include_diac:
        while i < n and DIAC_CHAR_RE.match(orig[i]):
            i += 1
    return i


def _clean_muwatta_noise(text: str) -> str:
    s = html.unescape(text)
    s = VOL1_INDEX_BRACKETS_RE.sub("", s)
    s = SHAMELA_HASH_AT_RE.sub(r"\1", s)
    s = REPEATED_QUOTES_RE.sub("", s)
    s = clean_raw_markup(s, preserve_newlines=True)
    return s.strip()


def _unwrap_page_events(raw_text: str) -> list[tuple[str, str]]:
    """Split a Turath page into ordered ('title1'|'title2'|'text', content) events.

    Rescues the 7 swallowed title spans where </span> closed mid-sentence after '\\n\\n'.
    """
    text = html.unescape(raw_text)
    events: list[tuple[str, str]] = []
    pos = 0
    for m in TITLE_SPAN_RE.finditer(text):
        before = text[pos : m.start()].strip()
        if before:
            events.append(("text", before))
        attrs = m.group(1)
        inner = m.group(2)
        m_lvl = re.search(r'data-level="(\d+)"', attrs)
        lvl = int(m_lvl.group(1)) if m_lvl else 2
        if "\n\n" in inner:
            head, swallowed = inner.split("\n\n", 1)
            events.append((f"title{lvl}", re.sub(r"\s+", " ", head).strip()))
            if swallowed.strip():
                events.append(("swallowed_text", swallowed.strip()))
        else:
            events.append((f"title{lvl}", re.sub(r"\s+", " ", inner).strip()))
        pos = m.end()
    after = text[pos:].strip()
    if after:
        events.append(("text", after))

    merged: list[tuple[str, str]] = []
    for kind, val in events:
        if kind == "text" and merged and merged[-1][0] == "swallowed_text":
            merged[-1] = ("text", merged[-1][1] + " " + val)
        else:
            merged.append((kind, val))
    return [("text" if k == "swallowed_text" else k, v) for k, v in merged]


def _split_trailing_malik(text: str) -> tuple[str, str]:
    """Separate trailing Imam Malik / Yahya commentary from a hadith/athar body."""
    unv = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    for mm in TRAILING_MALIK_RE.finditer(unv):
        if mm.start() <= 12:
            continue
        pre = unv[max(0, mm.start() - 10) : mm.start()]
        # Never cut inside 'أنس بن مالك' / 'كعب بن مالك' / 'سراقة بن مالك' / 'مالك بن الحويرث'
        if "بن " in pre[-6:] or "ابن " in pre[-7:]:
            continue
        # Note: if 'قال مالك: وبلغني أنه لم يكن...' appears AFTER a complete hadith (e.g. 38/3),
        # OR 'قال مالك، عن نافع...' appears after a complete quoted hadith (e.g. 37/1), it IS a trailing note!
        # Only skip if it's right at the start of a chained isnad (<= 25 chars from start)!
        if mm.start() <= 25 and MALIK_ISNAD_OPENER_RE.match(unv[mm.start() :]):
            continue
        orig_pos = _map_clean_pos_to_orig(text, mm.start())
        head = text[:orig_pos].strip()
        tail = text[orig_pos:].strip()
        if len(normalize_ar(head).split()) >= 3 and len(normalize_ar(tail).split()) >= 3:
            return head, tail
    return text, ""


def _has_prophetic_matn(text: str) -> bool:
    """True if text genuinely attributes a statement/action/event to Prophet Muhammad ﷺ."""
    unv = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    cleaned = NON_PROPHETIC_APPOSITIVE_RE.sub(" ", unv)
    return bool(PROPHET_SIGNAL_RE.search(cleaned))


def _is_qudsi_matn(text: str) -> bool:
    """True for authentic Hadith Qudsi (excluding Quranic ﴿...﴾ citations & Ibrahim p2385)."""
    no_q = QURAN_PLACEHOLDER_RE.sub(" __QURAN__ ", text)
    norm_exp = normalize_ar(expand_islamic_ligatures(no_q))
    if "ابراهيم" in norm_exp and "وقار يا ابراهيم" in norm_exp:
        return False
    return bool(QUDSI_UNVOC_RE.search(norm_exp))


# ── SEQUENTIAL MUWATTA ISNAD CHAIN-WALKER ────────────────────────────────────────────────────

# Step 0 of chain: Yahya / Ziyad / Malik opening
MUWATTA_LEAD_ISNAD_UNVOC_RE = re.compile(
    r"^(?:«\s*)?(?:و\s*)?(?:"
    r"(?:قال\s*:\s*)?(?:حدثن[اي]|حدثنا|اخبرن[اي])[،,\s]+(?:يحيي(?:\s+بن\s+يحيي(?:\s+الليثي)?)?\s*[،,]?\s*)?"
    r"(?:عن\s+زياد\s+بن\s+عبد\s+الرحمن\s+قال\s*:\s*حدثنا\s+مالك|"
    r"زياد\s*[،,]?\s*عن\s+مالك|"
    r"(?:عن\s+)?مالك(?:\s+بن\s+انس)?)|"
    r"قال\s+يحيي\s*[:,،]?\s*(?:قال|عن|حدثن[اي]|حدثنا|اخبرن[اي])\s+مالك|"
    r"قال\s+مالك|"
    r"عن\s+مالك"
    r")(?:\s*»)?\s*[،,:\s]*"
)

# Single sequential link inside the isnad chain (starts strictly at current cursor `pos`!)
# Captures: group(1)=link_verb, group(2)=narrator_name
# Stops strictly BEFORE any action verb, quote, period, or next 'عن '/'أن ' link!
# NOTE: NEVER put 'علي' here because 'عَلِيّ' (Ali) normalizes identically to 'عَلَى'!
CHAIN_STOP_VERBS = (
    r"قال|قالت|قالا|قالوا|يقول|تقول|يقولون|كان|كانت|كانا|كانوا|سيل|سيلت|سيلا|سيلوا|سال|سالت|سالوا|"
    r"امر|امرت|نهي|صلي|صلت|توضا|كتب|بعث|قضي|طاف|احرم|استعمل|اعتق|اعتقت|طلق|خطب|"
    r"حج|صام|افطر|راي|رايت|شهدت|دخل|دخلت|خرج|خرجت|اتي|اتت|جاء|جاءت|باع|اشتري|ابتاع|ورث|"
    r"ضرب|جلد|قطع|قتل|تزوج|نكح|ارضع|اعطي|قسم|نادي|اعترف|اصاب|اخر|توفي|مات|مرض|هلك|"
    r"فقد|غسلت|رقد|وجد|اهل|اقام|مر|استاذن|ذبح|اختلفا|ارسله|ارسلاه|قيل|قدم|اذن|بني|قرا|"
    r"ارسل|ذكر|ادرك|اراد|فرق|اشتكت|فني|اخذ|اهدي|غدا|اتته|انما|قد|وهو|وهي|وكان|وكانت|ورجل|رجل\s+من|كثيرا|"
    r"يرفعه|يحدث|تحدث|يخبر|تخبر|اخبره|اخبرته|اخبرني|اخبراه|حدثه|حدثته|حدثني|حدثتني|سمع|سمعت|"
    r"انه|انها|انهما|انهم|ان\s|عن\s|عمن\s|في\s|الي\s|مع\s|بينما|لما|حين|اذا|يوم\s+عاشوراء|عام\s+|"
    r"زوج[ي]?\s+النبي|ام\s+المومنين|صاحب\s+رسول\s+الله|امراه\s+عمر|رضي\s+الله|[\uFD41-\uFD45]"
)
STEP_LINK_UNVOC_RE = re.compile(
    r"^(?:و\s*)?(?:"
    r"(?:انه\s+قال\s*[:,،]?\s*)?(?:انه\s+(?:قد\s+)?بلغه|انها\s+(?:قد\s+)?بلغها|بلغني|وبلغني|وانه\s+بلغني)\s*[،,:\.\s]*(?:عن|ان)?|"
    r"(?:انه\s+قال\s*[:,،]?\s*|انها\s+قالت\s*[:,،]?\s*|قال\s*[:,،]?\s*|قالت\s*[:,،]?\s*|يقول\s*[:,،]?\s*|تقول\s*[:,،]?\s*)?"
    r"(?:انه\s+سمع|انها\s+سمعت|انه\s+اخبره(?:\s*[:,،]?\s*عن)?|انها\s+اخبرتها(?:\s*[:,،]?\s*عن)?|"
    r"انهما\s+اخبراه(?:\s*[:,،]?\s*عن)?|انهما\s+سمعا|"
    r"اخبرني(?:\s*[:,،]?\s*عن)?|اخبره(?:\s*[:,،]?\s*عن)?|اخبرته(?:\s*[:,،]?\s*عن)?|اخبرتها(?:\s*[:,،]?\s*عن)?|"
    r"حدثني(?:\s*[:,،]?\s*عن)?|حدثتني(?:\s*[:,،]?\s*عن)?|حدثه(?:\s*[:,،]?\s*عن)?|حدثته(?:\s*[:,،]?\s*عن)?|"
    r"سمعت|سمع|ولقد\s+حدثتني|عن|ان)"
    r")\s+"
    r"((?:(?!\s(?:" + CHAIN_STOP_VERBS + r")\b)[^\n،,:؛«\"\.\!\؟\(\)]){2,56}?)"
    r"(?=\s*(?:،|:|؛|\.|«|\"|\b(?:" + CHAIN_STOP_VERBS + r")\b|$))"
)

# Optional brief appositive immediately attached to a narrator link
NARRATOR_APPOSITIVE_RE = re.compile(
    r"^(?:[،,\s]+(?:"
    r"(?:مولي|مولاه)\s+(?:ل|ال\s+)?(?:[^\n،,:؛«\"\.]{2,32}?)(?=\s*(?:،|:|\bقال|\bقالت|\bيقول|\bتقول|\bانه|\bانها|\bان\s|\bعن\s|\bسمع|\bاخبر|\bحدث|$))|"
    r"(?:من\s+ولد|من\s+ال\s+بني|اخي\s+بني|احد\s+بني|وهو\s+من\s+بني|رجل\s+من\s+بني)\s+(?:[^\n،,:؛«\"\.]{2,34}?)(?=\s*(?:،|:|\bقال|\bقالت|\bيقول|\bتقول|\bانه|\bانها|\bان\s|\bعن\s|\bسمع|\bاخبر|\bحدث|$))|"
    r"(?:و\s*[^\n،,:؛«\"\.]{2,20}[،,\s]+)?ابني\s+(?:[^\n،,:؛«\"\.]{2,42}?)(?=\s*(?:،|:|\bقال|\bقالت|\bانه|\bانها|\bان\s|\bعن\s|\bسمع|\bاخبر|\bحدث|$))|"
    r"ثم\s+الحارثي|"
    r"وكان\s+من\s+اصحاب\s+رسول\s+الله\s*(?:ﷺ)?|"
    r"امراه\s+عمر\s+بن\s+الخطاب|"
    r"وهي\s+اخت\s+ابي\s+سعيد\s+الخدري|"
    r"زوج[ي]?\s+(?:النبي|رسول\s+الله)\s*(?:ﷺ)?|"
    r"ام\s+المومنين|"
    r"صاحب\s+رسول\s+الله\s*(?:ﷺ)?|"
    r"رضي\s+الله\s+(?:تعالي\s+)?عن(?:ه|ها|هما|هم|هن)|"
    r"[\uFD41-\uFD45]"
    r"))+"
)

# Non-narrator subjects that indicate we have ALREADY stepped out of the isnad into a story Matn!
STORY_SUBJECT_STOP_RE = re.compile(
    r"^(?:(?:عن\s+|ان\s+)?(?:رسول\s+الله|النبي|نبي\s+الله)|"
    r"رجلا|رجل\b(?!\s+من\s+اصحاب)|الرجل|امراه|امراتين|صكوكا|الوضوء|نكاح|حديث\s+|عاملا|نصرانيا|قوم\b|"
    r"اعرابيا|اعرابي|ناسا|ناس|رجلين|سايلا|مخنثا|جاريه|خياطا|مسكينه|الوباء|تفسير|"
    r"تامر|تريه|يهود|قوما|غلاما|عبدا|شاه|ناقه|بعيرا|الكتاب|هذا|ذلك|ما\s|لا\s|من\s+(?!يثق))"
)


def _walk_muwatta_isnad(core_text: str) -> tuple[list[tuple[str, int, int]], int, bool]:
    """Sequentially walk the Muwatta isnad from char 0 without EVER jumping into the Matn!

    Returns:
        chain: list of (resolved_clean_name, clean_start, clean_end_after_appositive)
        matn_clean_start: clean character offset where the Matn cleanly begins
        is_balagh: True if Malik or an intermediate narrator used a balagh formula in the isnad
    """
    unv = strip_diacritics(core_text).translate(ARABIC_CHAR_MAP)
    pos = 0
    is_balagh = False

    # 1. Strip opening Yahya/Ziyad/Malik header
    m_lead = MUWATTA_LEAD_ISNAD_UNVOC_RE.match(unv)
    if m_lead:
        pos = m_lead.end()

    # Check if immediately followed by 'قال عروة: ولقد حدثتني...' or 'قالت زينب: وسمعت أمي...'
    m_direct_qala = re.match(
        r"^(?:قال|قالت)\s+([^\n،,:؛«\"\.]{2,32}?)\s*[:,،]\s*(?=(?:ولقد\s+حدثتني|وسمعت|سمعت|حدثتني|اخبرني))",
        unv[pos:],
    )
    chain: list[tuple[str, int, int]] = []
    if m_direct_qala:
        pos += m_direct_qala.end()

    # 2. Walk sequential narrator links starting STRICTLY at `pos`
    for _ in range(10):
        # Skip leading separators
        while pos < len(unv) and unv[pos] in " ،,:؛.-ـ\n":
            pos += 1
        if pos >= len(unv):
            break

        # Check standalone balagh right at pos ('أنه قد بلغه أن رسول الله ﷺ...')
        m_blg_bare = re.match(
            r"^(?:و\s*)?(?:انه\s+قال\s*[:,،]?\s*)?(?:انه\s+(?:قد\s+)?بلغه|انها\s+(?:قد\s+)?بلغها|بلغني|وبلغني|وانه\s+بلغني)\s*[،,:\.\s]*",
            unv[pos:],
        )
        if m_blg_bare:
            is_balagh = True
            # Peek ahead: if immediately 'أن رسول الله' / 'أن النبي', STOP here so Matn starts at 'أن رسول الله'!
            peek = unv[pos + m_blg_bare.end() :].lstrip(" ،,:")
            if re.match(r"^(?:ان|عن)\s+(?:رسول\s+الله|النبي)\b", peek):
                pos += m_blg_bare.end()
                break
            pos += m_blg_bare.end()
            continue

        # Peek ahead: NEVER consume 'أن رسول الله' / 'عن النبي' as a narrator link!
        if re.match(r"^(?:و\s*)?(?:ان|عن)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b", unv[pos:]):
            break

        # Peek ahead: handle dual-narrator conjunction 'وَعَنْ <X>' or 'وَ<X> أَنَّهُمَا'
        m_step = STEP_LINK_UNVOC_RE.match(unv[pos:])
        if not m_step:
            break

        # Check if this link itself contained a balagh marker
        link_head = unv[pos : pos + m_step.start(1)]
        if ISNAD_BALAGH_RE.search(link_head):
            is_balagh = True

        raw_name_unv = m_step.group(1).strip()
        raw_name_norm = normalize_ar(raw_name_unv)
        if STORY_SUBJECT_STOP_RE.match(raw_name_norm):
            break

        abs_s1 = pos + m_step.start(1)
        abs_e1 = pos + m_step.end(1)
        orig_name = core_text[
            _map_clean_pos_to_orig(core_text, abs_s1) : _map_clean_pos_to_orig(core_text, abs_e1, include_diac=True)
        ]
        cleaned = _clean_speaker(orig_name)
        if not cleaned:
            break

        # If this link started with 'أن <Name>' (NOT 'عن <Name>'), verify <Name> is followed by another chain link
        # OR is a narrator/Sahabi/Tabi'i, NOT an event clause like 'أن عمر بن عبد العزيز أخر الصلاة يوما'!
        after_name_pos = abs_e1
        m_app = NARRATOR_APPOSITIVE_RE.match(unv[after_name_pos:])
        if m_app:
            after_name_pos += m_app.end()

        after_name = unv[after_name_pos:].lstrip(" ،,:")
        # Check if 'أن <Name>' starts a narrative event rather than a speech-intro link!
        is_an_link = bool(re.match(r"^(?:و\s*)?ان\s*$", link_head.strip()))
        if is_an_link and chain and not re.match(
            r"^(?:قال|قالت|يقول|تقول|انه|انها|عن\s|ان\s|سمع|سمعت|"
            r"اخبره|اخبرته|اخبرني|اخبرتها|اخبر|حدثه|حدثته|حدثني|حدثتني|حدث|يرفعه|كان\s+يقول|كانت\s+تقول)\b",
            after_name,
        ):
            # e.g. 'عن ابن شهاب، أن عمر بن عبد العزيز أخر الصلاة يوما...' ->
            # Keep 'أن عمر بن عبد العزيز أخر الصلاة...' INSIDE the Matn, don't cut it off!
            # Still record if it's a Sahabi doing the action (for mawquf/marfu speaker)!
            resolved = _resolve_relative_speaker(unv[:abs_s1], cleaned)
            if _is_sahabi(resolved) or _is_tabii(resolved):
                # Record as speaker, but keep Matn starting at `pos` (preserving subject + action)!
                chain.append((resolved, abs_s1, pos))
            break

        resolved = _resolve_relative_speaker(unv[:abs_s1], cleaned)
        chain.append((resolved, abs_s1, after_name_pos))
        pos = after_name_pos

        # Check if a co-narrator follows immediately: 'و<Name2>' or 'وإسحاق بن عبد الله أنهما أخبراه...'
        m_co = re.match(
            r"^(?:[،,\s]+و\s*(?:عن\s+)?)([^\n،,:؛«\"\.]{2,42}?)(?=\s*(?:،|:|\bانهما\b|\bانهم\b|\bكانا\b|\bقالا\b|\bيقولان\b|\bعن\s))",
            unv[pos:],
        )
        if m_co and re.match(r"^(?:[،,\s]+)?(?:انهما|انهم|عن\s)", unv[pos + m_co.end() :]):
            pos += m_co.end()

        # If we just reached a Sahabi AND what follows is NOT another 'عن <Sahabi2>' / 'سمعت <Sahabi2>' link,
        # STOP IMMEDIATELY so we never step into the Sahabi's Matn!
        if _is_sahabi(resolved):
            nxt = unv[pos:].lstrip(" ،,:")
            if not re.match(
                r"^(?:و\s*)?(?:عن\s+(?!النبي|رسول\s+الله)|انه\s+سمع\s+(?!النبي|رسول\s+الله)|"
                r"انه\s+اخبره\s+عن|اخبره\s+عن)",
                nxt,
            ):
                break

    # Determine matn_clean_start
    matn_clean_start = pos
    if chain:
        # If the final recorded entry kept matn starting earlier (action-subject case), respect it
        last_name, last_s, last_end = chain[-1]
        if last_end <= last_s:
            matn_clean_start = last_end
        else:
            matn_clean_start = last_end

    return chain, matn_clean_start, is_balagh


def _extract_muwatta_speaker_and_matn(
    core_text: str, *, is_prophetic: bool
) -> tuple[str, str, bool]:
    """Strip Muwatta's isnad chain cleanly and return (speaker_name, matn_original, is_balagh)."""
    chain, matn_clean_start, is_balagh = _walk_muwatta_isnad(core_text)
    unv = strip_diacritics(core_text).translate(ARABIC_CHAR_MAP)

    speaker = chain[-1][0] if chain else ""
    cut_orig = _map_clean_pos_to_orig(core_text, matn_clean_start, include_diac=True)
    matn = core_text[cut_orig:].lstrip(" ،,:؛.-ـ\n")

    # Safety: if the chain had a non-prophetic action subject whose name was cut, make sure Matn has >= 3 words
    if len(normalize_ar(matn).split()) < 3:
        m_lead = MUWATTA_LEAD_ISNAD_UNVOC_RE.match(unv)
        if m_lead:
            co = _map_clean_pos_to_orig(core_text, m_lead.end(), include_diac=True)
            cand = core_text[co:].lstrip(" ،,:؛.-ـ\n")
            if len(normalize_ar(cand).split()) >= 3:
                matn = cand
        if len(normalize_ar(matn).split()) < 3:
            matn = core_text

    # Guard against residual isnad leak at start of matn (e.g. if 'حدثني...' survived)
    if ISNAD_LEAK_RE.search(normalize_ar(matn)[:80]):
        m_lead2 = MUWATTA_LEAD_ISNAD_UNVOC_RE.match(strip_diacritics(matn).translate(ARABIC_CHAR_MAP))
        if m_lead2:
            co2 = _map_clean_pos_to_orig(matn, m_lead2.end(), include_diac=True)
            cand2 = matn[co2:].lstrip(" ،,:؛.-ـ\n")
            if len(normalize_ar(cand2).split()) >= 3:
                matn = cand2

    # Story-frame Sahabi promotion:
    # When the isnad chain ends cleanly at a Tabi'i narrator or unresolved relative AND the narrative Matn
    # directly quotes/reports a Sahabi, promote `speaker` to that Sahabi WITHOUT cutting the Matn!
    if (not speaker or _is_tabii(speaker) or _is_unresolved_relative(speaker)) and not is_balagh:
        story_sah = _find_story_sahabi(matn)
        if story_sah:
            speaker = story_sah
    elif is_prophetic and is_balagh and not speaker:
        speaker = "بلاغ الإمام مالك"

    return speaker, matn, is_balagh


@dataclass
class _RawBlock:
    page_idx_1based: int
    vol: str | None
    page_num: int | None
    kitab_num: int
    chapter_ar: str
    raw_num: int | None
    text: str


@register_parser
class MalikParser(BaseBookParser):
    """Isolated Stage A parser for Muwatta Imam Malik (1699 — Yahya al-Laythi / Abdul-Baqi)."""

    book_id = 1699

    @property
    def expected_hadith_count(self) -> int | None:
        # Override BaseBookParser's meta.indexes.number_max (=256, max inside Kitab al-Hajj only!)
        return EXPECTED_NUMBERED_ENTRIES_1699

    def parse(self) -> list[RawExtractedItem]:
        # Pass 1: Walk all 2,643 pages, unwrap swallowed spans, track 61 Kutub + Abwab,
        # split multi-number pages, and stitch mid-sentence continuation pages!
        raw_blocks: list[_RawBlock] = []
        cur_kitab_num = 0
        cur_kitab_title = ""
        cur_bab_title = ""

        def _chapter_path() -> str:
            if cur_kitab_title and cur_bab_title:
                return f"{cur_kitab_title} > {cur_bab_title}"
            return cur_kitab_title or cur_bab_title

        for idx1, vol, page_num, raw_text, _fallback_ch in self.iter_author_pages(skip_non_author=True):
            events = _unwrap_page_events(raw_text)
            for kind, val in events:
                if kind == "title1":
                    title_clean = clean_raw_markup(val, preserve_newlines=False)
                    m_kn = KITAB_NUM_RE.match(title_clean)
                    cur_kitab_num = int(m_kn.group(1).translate(ARABIC_CHAR_MAP)) if m_kn else cur_kitab_num + 1
                    cur_kitab_title = title_clean
                    cur_bab_title = ""
                    continue
                if kind == "title2":
                    cur_bab_title = clean_raw_markup(val, preserve_newlines=False)
                    continue

                cleaned_val = _clean_muwatta_noise(val)
                if not cleaned_val:
                    continue
                stripped_q = cleaned_val.strip(' "\'«».-ـ')
                if not stripped_q or normalize_ar(stripped_q) in {"وحدثني", "حدثني"}:
                    continue

                chunks = [c.strip() for c in NUM_SPLIT_RE.split(cleaned_val) if c.strip()]
                for ch in chunks:
                    m_nh = NUM_HEAD_RE.match(ch)
                    if m_nh:
                        num_val = parse_arabic_int(m_nh.group(1))
                        body = m_nh.group(2).strip()
                        if not body:
                            continue
                        raw_blocks.append(
                            _RawBlock(
                                page_idx_1based=idx1,
                                vol=vol,
                                page_num=page_num,
                                kitab_num=cur_kitab_num,
                                chapter_ar=_chapter_path(),
                                raw_num=num_val,
                                text=body,
                            )
                        )
                        continue

                    nb0 = normalize_ar(ch)
                    if re.match(r"^(?:باب|كتاب)\b", nb0) and "\n" not in ch and len(ch) < 160:
                        m_inl = INLINE_BARE_BAB_MALIK_RE.match(ch)
                        if m_inl:
                            cur_bab_title = clean_raw_markup(m_inl.group(1), preserve_newlines=False)
                            ch = m_inl.group(2).strip()
                        else:
                            cur_bab_title = clean_raw_markup(ch.strip(' "\'«»'), preserve_newlines=False)
                            continue
                    else:
                        m_inl = INLINE_BARE_BAB_MALIK_RE.match(ch)
                        if m_inl:
                            cur_bab_title = clean_raw_markup(m_inl.group(1), preserve_newlines=False)
                            ch = m_inl.group(2).strip()

                    unv_ch = strip_diacritics(ch).translate(ARABIC_CHAR_MAP)
                    is_standalone = bool(STANDALONE_OPENER_UNVOC_RE.match(unv_ch)) or bool(
                        PURE_MALIK_FIQH_RE.match(unv_ch)
                    )
                    if not is_standalone and raw_blocks and raw_blocks[-1].kitab_num == cur_kitab_num:
                        raw_blocks[-1].text = raw_blocks[-1].text.rstrip() + " " + ch.lstrip()
                    else:
                        raw_blocks.append(
                            _RawBlock(
                                page_idx_1based=idx1,
                                vol=vol,
                                page_num=page_num,
                                kitab_num=cur_kitab_num,
                                chapter_ar=_chapter_path(),
                                raw_num=None,
                                text=ch,
                            )
                        )

        # Pass 2: Assign unique per-Kitab hadith_num, separate Malik commentaries,
        # walk isnad cleanly, fold ref-only stubs, and classify narration_type + grade_tier!
        items: list[RawExtractedItem] = []
        seen_kitab_nums: dict[tuple[int, int], int] = {}
        last_num_per_kitab: dict[int, int] = {}
        unnum_seq_after: dict[tuple[int, int], int] = {}
        last_sahabi_in_bab: dict[str, str] = {}

        for blk in raw_blocks:
            k = blk.kitab_num
            if blk.raw_num is not None:
                last_num_per_kitab[k] = blk.raw_num
                cnt = seen_kitab_nums.get((k, blk.raw_num), 0) + 1
                seen_kitab_nums[(k, blk.raw_num)] = cnt
                base_num_str = f"{k}/{blk.raw_num}" if cnt == 1 else f"{k}/{blk.raw_num} (م{cnt})"
            else:
                anchor_n = last_num_per_kitab.get(k, 0)
                useq = unnum_seq_after.get((k, anchor_n), 0) + 1
                unnum_seq_after[(k, anchor_n)] = useq
                suffix = "(م)" if useq == 1 else f"(م{useq})"
                base_num_str = f"{k}/{anchor_n} {suffix}"

            unv = strip_diacritics(blk.text).translate(ARABIC_CHAR_MAP)

            # A. Pure Imam Malik fiqh / legal opinion (NOT an isnad opener!)
            is_malik_isnad = bool(MALIK_ISNAD_OPENER_RE.match(unv))
            if (not is_malik_isnad) and PURE_MALIK_FIQH_RE.match(unv):
                matn_malik = blk.text
                m_pref = STRIP_MALIK_PREFIX_UNVOC_RE.match(unv)
                if m_pref:
                    cut_o = _map_clean_pos_to_orig(blk.text, m_pref.end(), include_diac=True)
                    cand_m = blk.text[cut_o:].lstrip(" ،,:؛.-ـ\n")
                    if len(normalize_ar(cand_m).split()) >= 3:
                        matn_malik = cand_m
                items.append(
                    self.make_item(
                        hadith_num=base_num_str,
                        vol=blk.vol,
                        page_num=blk.page_num,
                        chapter_ar=blk.chapter_ar,
                        sahabi_name="الإمام مالك بن أنس",
                        matn_original=matn_malik,
                        grade_tier="sahih",
                        grade_authenticated_by="رواية يحيى الليثي عن مالك (مقطوع)",
                        grade_note_ar="قول الإمام مالك الفقهي في الموطأ (مقطوع)",
                        narration_type="maqtu",
                    )
                )
                continue

            # B. Narration — split trailing Imam Malik commentary first!
            core_text, malik_tail = _split_trailing_malik(blk.text)
            core_norm = normalize_ar(core_text)

            # Fold pure ref-only stubs ('مثل ذلك' / 'بمثل ذلك' / 'مثل قول عائشة') into preceding entry
            if (
                items
                and items[-1].chapter_ar == blk.chapter_ar
                and len(core_norm.split()) <= 32
                and REF_STUB_END_RE.search(core_norm)
                and "«" not in core_text
                and '"' not in core_text
            ):
                items[-1].internal_takhrij.append(
                    {
                        "vol": blk.vol,
                        "page_num": blk.page_num,
                        "hadith_num": base_num_str,
                        "chapter_ar": blk.chapter_ar,
                        "grade_tier": items[-1].grade_tier,
                        "narration_type": items[-1].narration_type,
                        "reason": "ref_only_stub",
                    }
                )
                if malik_tail and len(normalize_ar(malik_tail).split()) >= 10:
                    tail_unv = strip_diacritics(malik_tail).translate(ARABIC_CHAR_MAP)
                    m_tp = STRIP_MALIK_PREFIX_UNVOC_RE.match(tail_unv)
                    tail_matn = malik_tail
                    if m_tp:
                        co = _map_clean_pos_to_orig(malik_tail, m_tp.end(), include_diac=True)
                        cm = malik_tail[co:].lstrip(" ،,:؛.-ـ\n")
                        if len(normalize_ar(cm).split()) >= 3:
                            tail_matn = cm
                    items.append(
                        self.make_item(
                            hadith_num=f"{base_num_str} (قول مالك)",
                            vol=blk.vol,
                            page_num=blk.page_num,
                            chapter_ar=blk.chapter_ar,
                            sahabi_name="الإمام مالك بن أنس",
                            matn_original=tail_matn,
                            grade_tier="sahih",
                            grade_authenticated_by="رواية يحيى الليثي عن مالك (مقطوع)",
                            grade_note_ar="قول الإمام مالك الفقهي في الموطأ (مقطوع)",
                            narration_type="maqtu",
                        )
                    )
                continue

            is_prophetic = _has_prophetic_matn(core_text)
            speaker, matn_orig, is_balagh = _extract_muwatta_speaker_and_matn(
                core_text, is_prophetic=is_prophetic
            )

            # Inherit Sahabi only on unattributed continuations in the exact same Bab (NOT on balaghat!)
            if not speaker and blk.chapter_ar in last_sahabi_in_bab and not is_balagh:
                speaker = last_sahabi_in_bab[blk.chapter_ar]

            narration_type: NarrationType
            grade_tier: GradeTier
            auth_by = ""
            note_parts: list[str] = []

            if is_prophetic:
                if is_balagh:
                    narration_type = "muallaq"
                    grade_tier = "unknown"
                    note_parts.append("بلاغ مالك المرفوع — يُورَّث حكمه في المرحلة 3 العالمية")
                    if not speaker:
                        speaker = "بلاغ الإمام مالك"
                elif _is_sahabi(speaker):
                    narration_type = "qudsi" if _is_qudsi_matn(matn_orig) else "marfu"
                    grade_tier = "sahih"
                    auth_by = "الإمام مالك (الموطأ — مسند موصول)"
                elif _is_tabii(speaker) or not speaker:
                    narration_type = "muallaq"
                    grade_tier = "unknown"
                    if not speaker:
                        speaker = "بلاغ الإمام مالك"
                    note_parts.append(
                        f"مرسل في الموطأ ({speaker}) — يُورَّث حكمه في المرحلة 3 العالمية"
                    )
                else:
                    narration_type = "qudsi" if _is_qudsi_matn(matn_orig) else "marfu"
                    grade_tier = "sahih"
                    auth_by = "الإمام مالك (الموطأ — مسند موصول)"
            else:
                if _is_sahabi(speaker):
                    narration_type = "mawquf"
                    if is_balagh:
                        grade_tier = "unknown"
                        note_parts.append("موقوف بلاغ في الموطأ — يُورَّث حكمه في المرحلة 3")
                    else:
                        grade_tier = "sahih"
                        auth_by = "الإمام مالك (الموطأ — موقوف متصل)"
                else:
                    narration_type = "maqtu"
                    if is_balagh:
                        grade_tier = "unknown"
                        note_parts.append("مقطوع بلاغ في الموطأ")
                    else:
                        grade_tier = "sahih"
                        auth_by = "الإمام مالك (الموطأ — مقطوع متصل)"
                    if not speaker:
                        speaker = "الإمام مالك بن أنس"

            if speaker and _is_sahabi(speaker):
                last_sahabi_in_bab[blk.chapter_ar] = speaker

            # Attach trailing Malik commentary note (emit standalone 'سئل مالك' Q&A as separate maqtu!)
            emit_malik_qa = False
            if malik_tail:
                tail_unv = strip_diacritics(malik_tail).translate(ARABIC_CHAR_MAP)
                if STANDALONE_MALIK_QUESTION_RE.match(tail_unv) and len(normalize_ar(malik_tail).split()) >= 12:
                    emit_malik_qa = True
                else:
                    note_parts.append("تعليق مالك: " + clean_raw_markup(malik_tail, preserve_newlines=False)[:320])

            items.append(
                self.make_item(
                    hadith_num=base_num_str,
                    vol=blk.vol,
                    page_num=blk.page_num,
                    chapter_ar=blk.chapter_ar,
                    sahabi_name=speaker,
                    matn_original=matn_orig,
                    grade_tier=grade_tier,
                    grade_authenticated_by=auth_by,
                    grade_note_ar=" | ".join(note_parts),
                    narration_type=narration_type,
                    raw_footnote=malik_tail[:500] if malik_tail else "",
                )
            )

            if emit_malik_qa:
                tail_unv = strip_diacritics(malik_tail).translate(ARABIC_CHAR_MAP)
                m_tp = re.match(r"^(?:قال\s+يحيي\s*[:,،]?\s*)?(?:و\s*)?", tail_unv)
                tail_matn = (
                    malik_tail[_map_clean_pos_to_orig(malik_tail, m_tp.end(), include_diac=True) :].lstrip(
                        " \u064B\u064C\u064D\u064E\u064F\u0650\u0651\u0652\u0670،,:؛.-ـ\n"
                    )
                    if m_tp
                    else malik_tail
                )
                items.append(
                    self.make_item(
                        hadith_num=f"{base_num_str} (قول مالك)",
                        vol=blk.vol,
                        page_num=blk.page_num,
                        chapter_ar=blk.chapter_ar,
                        sahabi_name="الإمام مالك بن أنس",
                        matn_original=tail_matn,
                        grade_tier="sahih",
                        grade_authenticated_by="رواية يحيى الليثي عن مالك (مقطوع)",
                        grade_note_ar="سؤال وجواب للإمام مالك في الموطأ (مقطوع)",
                        narration_type="maqtu",
                    )
                )

        return items
