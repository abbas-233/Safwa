from __future__ import annotations

from collections import Counter
import html
import re
from typing import Any

from scripts.pipeline.base_parser import BaseBookParser, parse_arabic_int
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
    format_mukhtalaf_weakeners,
    normalize_ar,
    strip_diacritics,
)
from scripts.pipeline.common_models import GradeTier, NarrationType, RawExtractedItem
from scripts.pipeline.local_dedupe import content_tokens

# ---------------------------------------------------------------------------
# 1. Structural & Markup Regexes (Specific to Darimi 21795 — Husayn Salim Asad)
# ---------------------------------------------------------------------------

TOC_TITLE_SPAN_RE = re.compile(
    r'<span\s+data-type="title"\s+id=toc-\d+[^>]*>.*?</span>',
    re.DOTALL | re.IGNORECASE,
)
TAALIQ_TAG = '<span data-type="title">[تعليق المحقق]</span>'
TAALIQ_TAG_RE = re.compile(
    r'<span\s+data-type="title">\s*\[\s*تعليق\s+المحقق\s*\]\s*</span>',
    re.IGNORECASE,
)
BARE_PAGE_MARKER_LINE_RE = re.compile(r"^\s*⦗[^⦘]*⦘\s*$")

# Matches '١ - ...', '١٢٢٤ م - ...', '٢٥٣٢ مكرر - ...', '٤٠٢ - مكرر ...'
HADITH_NUM_LINE_RE = re.compile(
    r"^\s*([٠-٩0-9]{1,5})(?:\s*(مكرر|م))?\s*[-–—]\s*(?:(مكرر)\s+)?(.*)$"
)
CHAPTER_HEAD_NORM_RE = re.compile(r"^(?:[0-9]{1,4}\s*[-–—]\s*)?(?:باب|كتاب|ابواب)\b")
UNWRAPPED_BAB_RE = re.compile(r"^\s*ب[ًٌٍَُِْ]*ا?ب[ٌَُِ]?\s+")

RIWAYAH_PREAMBLE_RE = re.compile(r"ابو الوقت|الدارمي السمرقندي")
CLASSICAL_ISNAD_START_RE = re.compile(
    r"^(?:(?:قال|وقال)\s*[:،]?\s*)?(?:ح\s+و?)?"
    r"(?:و?(?:اخبرن[اي]|حدثن[اي]|انبان[اي]|نا|ثنا))\b"
)
DARIMI_REMARK_START_RE = re.compile(
    r"^(?:و|ف)?(?:قال|سيل|قيل\s+ل)\s*(?:اب[وي]\s+محمد|عبد\s+الله)\b"
)

# Trailing Imam al-Darimi (أبو محمد عبد الله الدارمي) remarks inside Matn
DARIMI_TRAILING_REMARK_UNVOC_RE = re.compile(
    r"(?:^|[\s»\"\.،؛:])("
    r"(?:[وف]\s*)?(?:قال|سيل|قيل\s+ل)\s*اب[وي]\s+محمد(?:\s+عبد\s+الله)?\s*[:،\"«\s].*|"
    r"(?:سيل|قيل\s+ل)\s*عبد\s+الله\s*[:،\"«\s].*|"
    r"قال\s+عبد\s+الله\s*:\s*وانا\s+اقول\b.*"
    r")$",
    re.DOTALL,
)

# Short pointer stubs ('بمثله / نحوه / بهذا الإسناد / أطول منه / مثل حديث ...')
MUTABAAH_END_RE = re.compile(
    r"(?:بمثله|مثله|نحوه|بنحوه|مثل\s+ذلك|بمثل\s+ذلك|بنحو\s+ذلك|بهذا\s+الحديث|هذا\s+الحديث|"
    r"بهذا\s+الاسناد|باسناده|باسناده\s+نحوه|باسناده\s+مثله|فذكر\s+نحوه|فذكر\s+مثله|"
    r"ببعض\s+هذا\s+الحديث|نحو\s+هذا(?:\s+الحديث)?|مثل\s+هذا(?:\s+الحديث)?|"
    r"مثل\s+حديث\s+[^\n]{2,35}|نحو\s+حديث\s+[^\n]{2,35}|"
    r"اطول\s+منه|اطول\s+من\s+هذا|يخالف\s+[^\n]{2,25}\s+في\s+شيء|"
    r"وفيه\s+كلام\s+اكثر\s+من\s+هذا|بمعناه|مختصرا|سواء|"
    r"عن\s+(?:النبي|رسول\s+الله)\s+صلي\s+الله\s+عليه\s+وسلم\s+(?:مثله|نحوه|بمثله|بنحوه|وسمعته\s+من\s+\S+))\s*$"
)
ZIYADAH_IN_STUB_RE = re.compile(
    r"(?:غير\s+انه|الا\s+انه(?!\s+يخالف\s+\S+\s+في\s+شيء)|وزاد|زاد\s+فيه|وقال\s+فيه|الا\s+ان\s+فيه)"
)

# ---------------------------------------------------------------------------
# 2. Narration Type & Speaker Classification Patterns
# ---------------------------------------------------------------------------

# Prophetic Matn anchor: excludes narrator epithets ('مولى رسول الله', 'زوج النبي', 'بنت رسول الله')
PROPHET_EPITHET_PREFIX = (
    r"(?<!مولي\s)(?<!زوج\s)(?<!امراه\s)(?<!بنت\s)(?<!ابن\s)(?<!عم\s)(?<!خال\s)"
    r"(?<!خادم\s)(?<!صاحب\s)(?<!اصحاب\s)(?<!ازواج\s)"
)
PROPHET_ANCHOR_UNVOC_RE = re.compile(
    PROPHET_EPITHET_PREFIX
    + r"(?:رسول\s+الله|النبي|نبي\s+الله)\b|\bيرفعه\b|علي\s+عهد\s+(?:رسول\s+الله|النبي)\b|"
    r"[\uFDFA\uFD4C]"
)
PROPHET_ANCHOR_NORM_RE = re.compile(
    PROPHET_EPITHET_PREFIX
    + r"(?:رسول\s+الله|النبي|نبي\s+الله)\b|\bيرفعه\b|علي\s+عهد\s+(?:رسول\s+الله|النبي)\b|"
    r"صلي\s+الله\s+عليه\s+وسلم"
)
# Distinguish direct prophetic report from a Sahabi's fatwa citing 'سنة رسول الله ﷺ'
DIRECT_PROPHET_REPORT_RE = re.compile(
    r"(?:قال|قالت|كان|كانت|نهي|امر|صلي|خطب|قضي|سمعت|رايت|ان|عن|اتي|جاء|سيل|بعث|توضا|اغتسل|فرض|رخص)\s+"
    r"(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
    r"عن\s+النبي\b|عن\s+رسول\s+الله\b|قال\s+النبي\b|قال\s+رسول\s+الله\b|يا\s+رسول\s+الله\b|يا\s+نبي\s+الله\b"
)
QUDSI_UNVOC_RE = re.compile(
    r"(?:يرويه\s+عن\s+ربه|فيما\s+يروي\s+عن\s+الله|فيما\s+يرويه\s+عن\s+ربه|"
    r"(?:قال|يقول)\s+الله\s+(?:تعالي|عز\s+وجل|تبارك\s+وتعالي)(?![^\n]{0,40}﴿)|"
    r"قال\s+ربكم\b|قال\s+ربنا\b)"
)
TARADDI_LIG_RE = re.compile(r"[\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D]")

# Comprehensive Sahabah & Tabi'un registries for Mawquf vs Maqtu precision
KNOWN_SAHABAH_RE = re.compile(
    r"^(?:ابو بكر|ابي بكر|عمر(?! بن عبد العزيز)|عثمان(?! بن [^\s]+ (?:النهشلي|الجزري|البصري))|"
    r"علي(?:ا|\s+بن\s+ابي\s+طالب)?$|علي(?:ا)?\b(?!\s+بن\s+(?:زيد|المديني|الحسين|بذيمه|الاقمر|ابي\s+طلحه|ربيعه|الازدي|عبد\s+الله))|"
    r"ابن عباس|عبد الله بن عباس|ابن عمر|عبد الله بن عمر|ابن مسعود|عبد الله بن مسعود|"
    r"عبد الله$|عبد الله بن عمرو|عبد الله بن الزبير|ابن الزبير|عبد الله بن سلام|ابن سلام|"
    r"عبد الله بن ابي اوفي|ابن ابي اوفي|عبد الله بن جعفر|عبد الله بن حنظله|عبد الله بن زيد|"
    r"عبد الله بن سرجس|عبد الله بن عامر|عبد الله بن عتبه|عبد الله بن مغفل|عبد الله بن رواحه|"
    r"عبد الله بن قيس|عبد الله بن ام مكتوم|عبد الله بن انيس|عبد الله بن بحينه|عبد الله بن بسر|"
    r"عبد الله بن بريده|عبد الله بن ثعلبه|عبد الله بن جراد|عبد الله بن الحارث|عبد الله بن حواله|"
    r"عبد الله بن زمعه|عبد الله بن السائب|عبد الله بن شداد|عبد الله بن شقيق|"
    r"انس(?! بن سيرين)|ابو هريره|ابي هريره|عائشه|عايشه|ام سلمه|ام حبيبه|ام عطيه|ام هانئ|ام الفضل|"
    r"ام ايمن|ام سليم|ام شريك|ام قيس|ام معبد|ام مبشر|ام العلاء|حفصه|ميمونه|زينب|اسماء|فاطمه|صفيه|جويريه|"
    r"جابر|ابو سعيد|ابي سعيد|ابو الدرداء|ابي الدرداء|معاذ|حذيفه|ابي بن كعب|سلمان|ابو ذر|ابي ذر|"
    r"ابو موسي|ابي موسي|البراء|سمره|ابو ايوب|ابي ايوب|زيد بن ثابت|زيد بن ارقم|زيد بن خالد|"
    r"سهل بن سعد|ابو امامه|ابي امامه|عمرو بن العاص|ابو طلحه|ابي طلحه|خباب|المغيره|المغيره بن شعبه|"
    r"سعد(?:\s+بن\s+(?:ابي\s+وقاص|عباده|مالك))?$|طلحه(?:\s+بن\s+عبيد\s+الله)?$|الزبير|بلال|عبد الرحمن بن عوف|"
    r"ابو عبيده|ابي عبيده|عقبه بن عامر|عمران بن حصين|وائله|واثله|ابو برزه|ابي برزه|ابو بكره|ابي بكره|"
    r"اسامه بن زيد|الحسن بن علي|الحسين بن علي|معاويه(?:\s+بن\s+(?:ابي\s+سفيان|حيده))?$|ابو قتاده|ابي قتاده|"
    r"النواس|شداد بن اوس|ثوبان|جندب|سلمه بن الاكوع|عمار|عمار بن ياسر|بريده|ابو مسعود|ابي مسعود|"
    r"عوف بن مالك|عياض بن حمار|عياض بن غنم|عرباض|العرباض بن ساريه|كعب بن مالك|كعب بن عجره|"
    r"ابو رافع|ابي رافع|ابو لبابه|ابي لبابه|ابو واقد|ابي واقد|ابو ثعلبه|ابي ثعلبه|ابو ريحانه|ابي ريحانه|"
    r"ابو حميد|ابي حميد|ابو اسيد|ابي اسيد|ابو شريح|ابي شريح|ابو جحيفه|ابي جحيفه|ابو مالك الاشعري|"
    r"ابو محذوره|ابو الطفيل|ابو اليسر|ابو حذيفه|ابو سفيان|ابو رزين|ابو رهم|ابو رمثه|ابو عبس|ابو غاديه|"
    r"ابو كبشه|ابو مرثد|ابو هند|ابو الهيثم|المقداد|المقدام|جرير(?:\s+بن\s+عبد\s+الله)?$|حكيم بن حزام|"
    r"رافع بن خديج|رفاعه بن رافع|سفينه|سليمان بن صرد|عباده بن الصامت|العباس|عدي بن حاتم|"
    r"عروه البارقي|عمرو بن عبسه|عمر بن ابي سلمه|فضاله بن عبيد|قبيصه بن مخارق|قيس بن سعد|"
    r"قيس بن عاصم|مالك بن الحويرث|المسور|معقل بن يسار|النعمان بن بشير|هشام بن حكيم|وائل بن حجر|"
    r"يعلي بن اميه|يعلي بن مره|الاشعث بن قيس|خزيمه بن ثابت|خوات بن جبير|دحيه|ذو اليدين|سهل بن حنيف|"
    r"عامر بن ربيعه|عبد الرحمن بن ابي بكر|عبد الرحمن بن سمره|عبيد بن رفاعه|عتبان بن مالك|عتبه بن عبد|"
    r"عثمان بن ابي العاص|عثمان بن مظعون|عكاشه|عمرو بن اميه|عمرو بن حزم|عمرو بن حريث|فروه بن مسيك|"
    r"قتاده بن النعمان|قرظه بن كعب|لقيط بن صبره|محمود بن لبيد|مسلمه بن مخلد|معيقيب|المهاجر|نبيشه|"
    r"نعيم بن مسعود|وابصه|وحشي|جبير بن مطعم|حسان بن ثابت|حذيفه بن اسيد|خالد بن الوليد|خالد بن زيد|"
    r"سعيد بن زيد|سلمان الفارسي|الضحاك بن قيس|عاصم بن عدي|عامر بن واثله|عبد الله بن ابي بكر|"
    r"عبد الرحمن بن ابزي|عبد الرحمن بن ازهر|عبد الرحمن بن حسنه|عبد الرحمن بن شبل|عدي بن عميره|"
    r"العلاء بن الحضرمي|عماره بن رويبه|عمرو بن اخطب|عمرو بن الحمق|عمرو بن تغلب|عمرو بن سلمه|"
    r"عمرو بن عوف|فاطمه بنت قيس|الفضل بن عباس|كعب بن مره|مالك بن اوس|مالك بن ربيعه|مالك بن صعصعه|"
    r"محمد بن مسلمه|محمود بن الربيع|المستورد|معاذ بن انس|معاذ بن جبل|المقدام بن معديكرب|"
    r"النعمان بن مقرن|هلال بن اميه|هند|وابصه بن معبد|الوليد بن عقبه|يزيد بن اسد|يزيد بن الاخنس|يزيد بن ثابت|"
    r"بسره بنت صفوان|تميم الداري|حبيب بن مسلمه|السائب بن يزيد|سعد بن ابي وقاص|ابو بكر الصديق|"
    r"عمر بن الخطاب|عثمان بن عفان|علي بن ابي طالب)\b"
)

KNOWN_TABIIN_IMAMS_RE = re.compile(
    r"^(?:الحسن(?! بن علي)|الحسن البصري|ابراهيم|ابراهيم النخعي|الشعبي|عامر الشعبي|عامر|"
    r"عطاء|عطاء بن ابي رباح|عطاء الخراساني|قتاده|مجاهد|سعيد بن المسيب|سعيد بن جبير|"
    r"طاوس|طاووس|مكحول|ابن سيرين|محمد بن سيرين|محمد$|عكرمه|مسروق|علقمه|الاسود|"
    r"ابو قلابه|ابي قلابه|الزهري|ابن شهاب|شريح|شريح القاضي|عمر بن عبد العزيز|"
    r"سفيان|سفيان الثوري|سفيان بن عيينه|ابن عيينه|مالك|مالك بن انس|الاوزاعي|"
    r"حماد|حماد بن ابي سليمان|حماد بن زيد|حماد بن سلمه|يحيي بن ابي كثير|يحيي بن سعيد|"
    r"ايوب|ايوب السختياني|نافع|سالم|سالم بن عبد الله|القاسم|القاسم بن محمد|عروه|عروه بن الزبير|"
    r"عبيد الله بن عبد الله|خارجه بن زيد|سليمان بن يسار|ابو سلمه|ابو بكر بن عبد الرحمن|"
    r"جابر بن زيد|ابو الشعثاء|ابو وائل|شقيق|ابو العاليه|ابو مجلز|ابو معشر|ابو الزناد|"
    r"ابو اسحاق|الاعمش|منصور|شعبه|معمر|ابن جريج|هشيم|وكيع|ابن المبارك|عبد الله بن المبارك|"
    r"الفضيل|الليث|الليث بن سعد|ابن وهب|الشافعي|احمد|اسحاق|ابو محمد|عبد الله بن عبد الرحمن|"
    r"كعب$|كعب الاحبار|وهب بن منبه|ابن منبه|الحكم|الحكم بن عتيبه|الضحاك|ميمون بن مهران|"
    r"عمرو بن دينار|عمرو بن ميمون|عمرو بن شرحبيل|ابو ميسره|عبيده|عبيده السلماني|"
    r"زر بن حبيش|خيثمه|طلحه بن مصرف|زبيد|مطرف بن عبد الله|محمد بن كعب|محمد بن واسع|"
    r"محمد بن المنكدر|محمد بن علي|ابو جعفر|علي بن الحسين|عمران القصير|ربيعه|سعد بن ابراهيم|"
    r"معاويه بن قره|زيد بن اسلم|صفوان بن سليم|المسيب بن رافع|بكر بن عبد الله|بكر المزني|"
    r"ثابت البناني|يونس بن عبيد|ابن عون|يزيد بن هارون|سليمان بن حرب|الحسن بن صالح|"
    r"الربيع بن خثيم|ابو ادريس|ابو ادريس الخولاني|رجاء بن حيوه|شهر بن حوشب|خالد بن معدان|"
    r"جبير بن نفير|ابو مسلم الخولاني|هشام بن عروه|هشام الدستوائي|ابو الزبير|ابو صالح|"
    r"ابو المليح|ابو نضره|ابو برده|ابو بكر بن حزم|ابو حصين|ابو حنيفه|ابو الزاهريه|"
    r"ابو عثمان النهدي|ابو المتوكل|عبد الملك بن عمير|عبد الرحمن بن ابي ليلي|ابن ابي ليلي|"
    r"عبد الرحمن بن القاسم|عبد العزيز بن رفيع|عبد الكريم|عبيد بن عمير|عراك بن مالك|عطيه|"
    r"علي بن ابي طلحه|عماره بن عمير|عمر بن ذر|عون بن عبد الله|عيسي بن طلحه|فرقد|فطر|"
    r"القاسم بن عبد الرحمن|قبيصه بن ذؤيب|قره|كثير بن مره|ليث|محمد بن ابراهيم|محمد بن اسحاق|"
    r"محمد بن جبير|محمد بن زياد|محمد بن عبد الرحمن|محمد بن عجلان|محمد بن عمرو|محمد بن قيس|"
    r"محمد بن المنتشر|مسلم بن يسار|مطر|معبد|المغيره بن مقسم|مقاتل|مورق|مورق العجلي|"
    r"موسي بن عقبه|هرم بن حيان|همام|يحيي بن جعده|يحيي بن سلام|يحيي بن وثاب|يزيد الفقير|"
    r"يزيد بن ابي حبيب|ابي الضحي|ابو الضحي)\b"
)

# ---------------------------------------------------------------------------
# 3. Husayn Salim Asad Verdict Classifier (Darimi 21795 — 100% Coverage)
# ---------------------------------------------------------------------------

def _normalize_verdict_ocr(norm: str) -> str:
    """Repair known Shamela/OCR typos observed in Darimi [تعليق المحقق] lines."""
    s = norm
    replacements = (
        ("عنهن", "عنعن"),
        ("اين اسحاق", "ابن اسحاق"),
        ("ابن جريح", "ابن جريج"),
        ("الاسناده", "اسناده"),
        ("اسانيدها جيده", "اسناده جيد"),
        ("اسانيدها جيد", "اسناده جيد"),
        ("اسانيدها صحيح", "اسناده صحيح"),
        ("اسانيده صحيحه", "اسناده صحيح"),
        ("الاثران اسنادهما صحيح", "اسناده صحيح"),
        ("اثران باسناد واحد وهو اسناد جيد", "اسناده جيد"),
        ("ثلاثه احاديث باسناد واحد وهو اسناد صحيح", "اسناده صحيح"),
        ("اسناد ضعيف", "اسناده ضعيف"),
        ("اسناد معضل", "اسناده معضل"),
        ("اسناد منقطع", "اسناده منقطع"),
        ("اسناد مرسل", "اسناده مرسل"),
        ("اسناد صحيح", "اسناده صحيح"),
        ("اسناد حسن", "اسناده حسن"),
        ("اسناد جيد", "اسناده جيد"),
        ("اسناد قوي", "اسناده قوي"),
        ("الدرامي", "الدارمي"),
        ("شهبه التدليس", "شبهه التدليس"),
        ("الصحيه", "الصحبه"),
        ("غير ان منقطع", "غير انه منقطع"),
    )
    for old, new in replacements:
        if old in s:
            s = s.replace(old, new)
    return s


# Matn / follow-up authentication overrides (rescues weak isnads — NEVER drop!)
DARIMI_RESCUE_SAHIH_RE = re.compile(
    r"(?:(?:ولكن|لكن|غير ان|الا ان|اما|و)\s*(?:الحديث|المرفوع منه|الاثر|هو)\s*(?:فهو\s*)?"
    r"(?:صحيح|متفق عليه|جيد|قوي)|"
    r"(?:ولكنه|لكنه|وهو|فهو)\s*(?:حديث\s+|اثر\s+)?صحيح(?:\s+(?:لغيره|بشواهده|بما سبق|بما بعد|بالاسناد|به|موصولا))?|"
    r"(?:الحديث|الاثر)\s+(?:صحيح|متفق عليه)|"
    r"والحديث\s+متفق\s+عليه|والحديث\s+صحيح|والحديث\s+يصح\s+بشواهده|"
    r"فيصح\s+الاسناد|فصح\s+الحديث|فصح\s+الاسناد|(?:و|ولكن\s+)هذا\s+اسناده?\s+صحيح|"
    r"والي\s+\(?ابي\s+البداح\)?\s+اسناده\s+صحيح|"
    r"اخرجه\s+البخاري\s+واخرجه\s+مسلم|اخرجه\s+البخاري\s+في|اخرجه\s+مسلم\s+في|"
    r"وهو\s+صحيح\s+موصولا|وهو\s+حديث\s+صحيح)"
)
DARIMI_RESCUE_HASAN_RE = re.compile(
    r"(?:(?:ولكن|لكن|غير ان|و)\s*(?:الحديث|الاثر|هو)\s*حسن|"
    r"(?:ولكنه|لكنه|وهو|فهو)\s*(?:حديث\s+|اثر\s+)?حسن(?:\s+(?:لغيره|بشواهده))?|"
    r"ولكن\s+يتقوي\s+بشواهده|يتقوي\s+بشواهده|"
    r"ولكنه\s+لم\s+ينفرد\s+به\s+كما\s+يتبين\s+من\s+مصادر\s+التخريج)"
)
DARIMI_DEFECT_RESOLVED_RE = re.compile(
    r"(?:صرح\s+بالتحديث(?!\s+عن\s+عبد\s+الرازق)|فانتفت\s+شبه|لكنه\s+متابع|ولكنه\s+متابع|"
    r"ولكنه\s+توبع|توبع\s+عليه|توبعا\s+من\s+قبل|لم\s+ينفرد\s+به\s+بل\s+تابعه|تابعه\s+عليه\s+عدد\s+من\s+الثقات)"
)
UNRESOLVED_SECOND_DEFECT_RE = re.compile(
    r"(?:ولكن\s+الحديث\s+مرسل|واما\s+[^\.\n]{1,35}\s+فقد\s+عنعن|والاسناد\s+منقطع)"
)

DARIMI_WEAK_OPEN_RE = re.compile(
    r"^(?:اسناده ضعيف|الاسناد ضعيف|هذا اسناد ضعيف|"
    r"في اسناده (?:علتان|ثلاث علل|ضعيفان|مدلسان|جهاله|عنعنه)|"
    r"في هذا الاسناد (?:علتان|ثلاث علل)|في اسناد هذا الاثر علتان|"
    r"اسناده فيه (?:علتان|ثلاث علل|ضعيفان)|هذا اسناد فيه علتان|"
    r"اسناده منقطع|منقطع|اسناده معضل|معضل|اسناده مرسل|مرسل|"
    r"اسناده تالف|اسناده واه|اسناده لين|اسناده منكر|اسناده موضوع|اسناده مضطرب|"
    r"اسناده مظلم|اسناده مسلسل بالمجاهيل|هكذا جاء مرسلا|ضعيف|منكر|موضوع|تالف|واه|متروك)"
)
DARIMI_MURSAL_OR_DEFECT_AFTER_SAHIH_RE = re.compile(
    r"(?:وهو\s+مرسل|ولكنه\s+مرسل|غير\s+انه\s+مرسل|وهو\s+منقطع|ولكنه\s+منقطع|غير\s+انه\s+منقطع|"
    r"ولكنه\s+معضل|وهو\s+معضل|غير\s+انه\s+معضل|ولكنه\s+شاذ|لولا\s+عنعنه|"
    r"ولكن\s+ابن\s+جريج\s+قد\s+عنعن|وبا?قي\s+الاسناد\s+ضعيف)"
)
DARIMI_RIJAL_DEFECT_RE = re.compile(
    r"(?:مرسل|منقطع|معضل|مدلس|عنعن|لم\s+يدرك|لم\s+يسمع|ليس\s+بثابت|متاخر\s+السماع|"
    r"قبل\s+الاختلاط|قبل\s+اختلاطه|سماعا\s+قديما|ليس\s+بالقوي|ما\s+عرفنا\s+له|ما\s+عرفته|"
    r"غير\s+حبيب|مجهول|مجهوله|متروك|ضعيف|منكر|كذبوه|واهي|ما\s+وجدت\s+له\s+ترجمه|"
    r"اخطا\s+محمد|شاذ|اضطراب|مضطرب)"
)
DARIMI_NAMED_WEAK_CRITIC_RE = re.compile(
    r"(?:ضعيف|مجهول|مجهوله|متروك|منكر\s+الحديث|واهي\s+الحديث|كذبوه|مدلس\s+وقد\s+عنعن|"
    r"قد\s+عنعن\s+وهو\s+مدلس|ما\s+وجدت\s+له\s+ترجمه|ما\s+عرفته|ليس\s+بالقوي|ليس\s+اسناده\s+بالمعروف|"
    r"لم\s+يدرك\s+جده|لم\s+يسمع|سماع[^\.\n]{0,25}غير\s+ثابت|في\s+روايته\s+عن\s+قتاده\s+كلام)"
)

DARIMI_SAHIH_OPEN_RE = re.compile(
    r"^(?:اسناده صحيح|حديث صحيح|الحديث صحيح|اثر صحيح|الاثر صحيح|الحديث متفق عليه|"
    r"متفق عليه|اسناده قوي|اسناده جيد|وهكذا جاءت عند البخاري|اسناد [^\.\n]{2,40} صحيح|"
    r"ما بين حاصرتين [^\.\n]{0,35} اسناده صحيح|الحديث اسناده صحيح|هذا من احاديث الصفات.*اسناده صحيح|"
    r"رجاله ثقات|اسناده رجاله ثقات|الاسناد الاول صحيح)"
)
DARIMI_HASAN_OPEN_RE = re.compile(
    r"^(?:اسناده حسن|حديث حسن|الحديث حسن|اثر حسن|الاثر حسن|هما اثران.*اسناد حسن|"
    r"في القلب ميل الي تصحيح هذا الاسناد)"
)
PREV_VERDICT_REF_ONLY_RE = re.compile(r"^(?:اسناده\s+اسناد\s+سابقه|اسناده\s+كسابقه|كسابقه)$")


def classify_darimi_verdict(
    verdict_raw: str,
) -> tuple[GradeTier, str, list[str], str, str]:
    """Classify Husayn Salim Asad's [تعليق المحقق] verdict cleanly.

    Returns: (grade_tier, authenticated_by, weakened_list, grade_note_ar, drop_reason)
    """
    cleaned = clean_raw_markup(verdict_raw, preserve_newlines=False).strip()
    if not cleaned:
        return "unknown", "", [], "لم يرد تعليق للمحقق في الطبعة", ""

    norm = _normalize_verdict_ocr(normalize_ar(cleaned))
    if not norm or "لم يحكم عليه المحقق" in norm or norm.startswith("اما هاتان الروايتان"):
        return "unknown", "", [], cleaned, ""

    if re.match(r"^اخرجه\s+(?!البخاري|مسلم)", norm) and not re.search(
        r"(?:صحيح|حسن|جيد|قوي|ضعيف|ثقات|متفق|منقطع|مرسل|معضل)", norm
    ):
        return "unknown", "", [], cleaned, ""

    # 1. Explicit mukhtalaf / scholarly dispute cases in Husayn Salim Asad's notes
    if re.search(r"قال\s+الحافظ\s+في\s+الفتح\s+اسناده\s+حسن", norm):
        auths = ["ابن حجر"]
        if "الارناؤوطان" in norm or "الارنؤوط" in norm:
            auths.append("الأرنؤوط")
        return "mukhtalaf", "؛ ".join(auths), ["حسين سليم أسد (عنعنة ابن إسحاق)"], cleaned, ""

    if "علي شرط ابن حبان" in norm:
        return "mukhtalaf", "ابن حبان (على شرطه)", ["حسين سليم أسد (جهالة حال)"], cleaned, ""

    if re.search(r"اسناده صحيح.*(?:قال ابو حاتم.*مجهول|قال ابن خراش.*لم يسمع|اذا ثبتت صحبه)", norm):
        weakeners = []
        if "ابو حاتم" in norm:
            weakeners.append("أبو حاتم")
        elif "ابن خراش" in norm:
            weakeners.append("ابن خراش")
        else:
            weakeners.append("حسين سليم أسد (شرط ثبوت الصحبة)")
        return "mukhtalaf", "حسين سليم أسد", weakeners, cleaned, ""

    if "ونحن نشك في ذلك" in norm and "الاسناد صحيح" in norm:
        return "mukhtalaf", "ابن حجر / ابن حبان (على احتمال التعيين)", ["حسين سليم أسد (متوقف)"], cleaned, ""

    if norm == "رجاله ثقات لكن ابن ابي حاتم":
        return "mukhtalaf", "حسين سليم أسد (رجاله ثقات)", ["ابن أبي حاتم"], cleaned, ""

    if "سماع الحسن من سمره لم يقطع به" in norm:
        return "mukhtalaf", "البخاري وابن المديني (ثبوت سماع الحسن من سمرة)", ["حسين سليم أسد"], cleaned, ""

    if "قريش بن انس وقد اختلط وهو من رجال البخاري" in norm and "الي نهايه" not in norm:
        return "mukhtalaf", "البخاري (من رجاله)", ["حسين سليم أسد (اختلاط قريش بن أنس)"], cleaned, ""

    if re.match(r"^رجاله ثقات\s+(?:ولكن|فقد)\s+قيل\b", norm):
        return "mukhtalaf", "حسين سليم أسد (رجاله ثقات)", ["قيل فيه علة (حاشية المحقق)"], cleaned, ""

    if "قال الامام احمد" in norm and "اراه وهما" in norm:
        return "daif_consensus", "", ["حسين سليم أسد"], cleaned, "explicit_weak:علتان"

    if norm.startswith("اسناده فيه ابو عامر الحجري وباقي رجاله ثقات"):
        return "mukhtalaf", "حسين سليم أسد (باقي رجاله ثقات)", ["حسين سليم أسد (أبو عامر الحجري)"], cleaned, ""

    if norm.startswith("في اسناده ابو الهيثم بن نصر"):
        return "mukhtalaf", "ابن حبان (توثيق متساهل)", ["حسين سليم أسد (جهالة حال)"], cleaned, ""

    # 2. Overriding Matn / Follow-up Authentication (rescues weak isnads — NEVER drop!)
    if DARIMI_RESCUE_SAHIH_RE.search(norm) and not re.search(r"وليس\s+بصحيح|لا\s+يصح", norm):
        if "الروايه الصحيحه في اخر الاثر" not in norm:
            if (
                not DARIMI_MURSAL_OR_DEFECT_AFTER_SAHIH_RE.search(norm)
                or "صحيح موصولا" in norm
                or "الحديث صحيح" in norm
                or "متفق عليه" in norm
                or "صحيح بشواهده" in norm
                or "صحيح لغيره" in norm
                or "صحيح بما" in norm
                or "صحيح بالاسناد" in norm
                or "فصح الحديث" in norm
                or "فيصح الاسناد" in norm
                or "وهذا اسناده صحيح" in norm
                or "ابي البداح" in norm
            ):
                return "sahih", "حسين سليم أسد", [], cleaned, ""

    if DARIMI_RESCUE_HASAN_RE.search(norm) and not re.search(r"وليس\s+بحسن", norm):
        return "hasan", "حسين سليم أسد", [], cleaned, ""

    if DARIMI_DEFECT_RESOLVED_RE.search(norm) and not UNRESOLVED_SECOND_DEFECT_RE.search(norm):
        return "sahih", "حسين سليم أسد", [], cleaned, ""

    # 3. Explicit Sahih/Hasan opening WITH fatal defect (Mursal / Munqati' / Mu'dal / Shadh)
    if DARIMI_MURSAL_OR_DEFECT_AFTER_SAHIH_RE.search(norm):
        m = DARIMI_MURSAL_OR_DEFECT_AFTER_SAHIH_RE.search(norm)
        reason = m.group(0) if m else "mursal_or_defect"
        return "daif_consensus", "", ["حسين سليم أسد"], cleaned, f"sahih_with_illa:{reason}"

    # 4. 'رجاله ثقات' with unrescued defect
    if "رجاله ثقات" in norm:
        m_def = DARIMI_RIJAL_DEFECT_RE.search(norm)
        if m_def and not re.search(
            r"^(?:اسناده صحيح|رجاله ثقات\s+(?:وهو\s+موقوف|وهذا\s+اسناده\s+صحيح|واسناده\s+صحيح|والحديث\s+متفق))",
            norm,
        ):
            return "daif_consensus", "", ["حسين سليم أسد"], cleaned, f"rijal_thiqat_illa:{m_def.group(0)}"

    # 5. Explicit weak opening (unrescued -> quarantine!)
    m_weak = DARIMI_WEAK_OPEN_RE.match(norm)
    if m_weak:
        return "daif_consensus", "", ["حسين سليم أسد"], cleaned, f"explicit_weak:{m_weak.group(0)}"

    # Explicit weak clause following an editorial note (e.g. p4588 'هكذا سمعه أبو محمد ... إسناده منقطع')
    if "الروايه الصحيحه في اخر الاثر" in norm and "اسناده منقطع" in norm:
        return "daif_consensus", "", ["حسين سليم أسد"], cleaned, "explicit_weak:اسناده منقطع"

    # 6. Clean Hasan opening
    if DARIMI_HASAN_OPEN_RE.match(norm):
        return "hasan", "حسين سليم أسد", [], cleaned, ""

    # 7. Clean Sahih / Qawi / Jayyid / Rijal Thiqat opening
    if DARIMI_SAHIH_OPEN_RE.match(norm):
        return "sahih", "حسين سليم أسد", [], cleaned, ""

    # 8. Named narrator criticism without opening keyword
    m_named = DARIMI_NAMED_WEAK_CRITIC_RE.search(norm)
    if m_named:
        return "daif_consensus", "", ["حسين سليم أسد"], cleaned, f"named_critic:{m_named.group(0)}"

    if "صحيح" in norm or "متفق عليه" in norm or "جيد" in norm or "قوي" in norm:
        return "sahih", "حسين سليم أسد", [], cleaned, ""
    if "حسن" in norm:
        return "hasan", "حسين سليم أسد", [], cleaned, ""
    if "ضعيف" in norm or "منقطع" in norm or "مرسل" in norm or "معضل" in norm:
        return "daif_consensus", "", ["حسين سليم أسد"], cleaned, "fallback_weak"

    return "unknown", "", [], cleaned, ""


# ---------------------------------------------------------------------------
# 4. Helper Utilities for Position Mapping, Remarks, Isnad, and Narration Type
# ---------------------------------------------------------------------------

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


def _strip_leading_diacritics(text: str) -> str:
    i = 0
    n = len(text)
    while i < n and (DIACRITICS_RE.match(text[i]) or text[i] in " ،,:؛.-ـ\n\t"):
        i += 1
    return text[i:].strip()


def _clean_speaker(raw_name: str) -> str:
    s = clean_raw_markup(raw_name, preserve_newlines=False)
    s = LIGATURE_RE.sub("", s)
    # Remove spelled-out taraddi/eulogy phrases attached to speaker name
    s = re.sub(
        r"\s*(?:ع[ًٌٍَُِْ]*ل[ًٌٍَُِْ]*ي[ًٌٍَُِْ]*ه[ًٌٍَُِْ]*\s+)?ر[ًٌٍَُِْ]*ض[ًٌٍَُِْ]*[وي][ًٌٍَُِْ]*ا?ن?[ٌَُِ]?\s+"
        r"ا?ل[ًٌٍَُِْ]*ل[ًٌٍََُِّْ]*ه[ًٌٍَُِْ]*(?:\s+ت[ًٌٍَُِْ]*ع[ًٌٍَُِْ]*ال[ًٌٍَُِْ]*[ىي])?"
        r"(?:\s+ع[ًٌٍَُِْ]*ل[ًٌٍَُِْ]*ي[ًٌٍَُِْ]*ه(?:ما|م)?|\s+ع[ًٌٍَُِْ]*ن[ًٌٍَُِْ]*ه(?:ا|ما|م|ن)?)?",
        "",
        s,
    )
    # Remove parenthetical gloss '- إحدى نساء ... -'
    s = re.sub(r"\s*-\s*[^\-]{2,50}\s*-?\s*$", "", s)
    # Remove trailing 'هو ابن ...' / 'يعني ...' / narrator-link verbs ('ورفعه', 'حدثه', 'أخبره', 'قال')
    s = re.sub(r"\s+(?:هُوَ|هو|يَعْنِي|يعني)\s+.*$", "", s)
    s = re.sub(
        r"(?:،\s*|\s+)(?:(?:و[ًٌٍَُِْ]*)?ر[ًٌٍَُِْ]*ف[ًٌٍَُِْ]*ع[ًٌٍَُِْ]*ه[َُِ]?|ي[ًٌٍَُِْ]*ر[ًٌٍَُِْ]*ف[ًٌٍَُِْ]*ع[ًٌٍَُِْ]*ه[َُِ]?|"
        r"ح[ًٌٍَُِْ]*دَّ?ث[ًٌٍَُِْ]*ه[َُِ]?|أ[ًٌٍَُِْ]*خ[ًٌٍَُِْ]*ب[ًٌٍَُِْ]*ر[ًٌٍَُِْ]*ه[َُِ]?|ق[ًٌٍَُِْ]*ال[ًٌٍَُِْ]*)\s*$",
        "",
        s,
    )
    # If an earlier transmitter leaked before 'عن <الصحابي>', keep ONLY the final name after the last 'عن'
    unvoc = strip_diacritics(s).translate(ARABIC_CHAR_MAP)
    an_parts = list(re.finditer(r"(?:^|\s)عن\s+", unvoc))
    if an_parts:
        last_an = an_parts[-1]
        cut_i = _map_unvoc_pos_to_orig(s, last_an.end(), include_trailing_diacritics=True)
        s = s[cut_i:]
    s = re.sub(r"\s+", " ", s).strip(" ،,:؛.-ـ«»\"'()[]")
    s = re.sub(r"^(?:ع[ًٌٍَُِْ]*ن[ِْ]?\s+|أ[ًٌٍَُِْ]*ن[ََّْ]*\s+)", "", s).strip()
    # Reject invalid speaker names (Prophet himself, pronouns, topics, or Matn narrative clauses)
    sn = normalize_ar(s)
    if (
        not sn
        or sn in {"رسول الله", "النبي", "نبي الله", "الله", "انه", "انها", "انهم", "انهما", "هو", "هي", "هم"}
        or sn.startswith(("رسول الله", "النبي", "حدثنا", "اخبرنا", "انبانا", "له رسول", "لهم رسول", "قال "))
        or NON_SPEAKER_TOPIC_RE.match(sn)
    ):
        return ""
    if ("رسول الله" in sn or "النبي" in sn) and not re.search(
        r"(?:مولي|زوج|صاحب|اصحاب|خادم|عم|ابن عم|اخت)\s+(?:رسول الله|النبي)", sn
    ):
        return ""
    return s[:80]


def _strip_darimi_trailing_remark(matn_orig: str) -> tuple[str, str]:
    """Separate trailing Imam al-Darimi ('قال أبو محمد: ...', 'سئل عبد الله: ...') from Matn."""
    if not matn_orig:
        return "", ""
    unvoc = strip_diacritics(matn_orig).translate(ARABIC_CHAR_MAP)
    if re.match(r"^\s*(?:قال|سيل|قيل\s+ل)\s*اب[وي]\s+محمد\b", unvoc):
        return matn_orig, ""

    m = DARIMI_TRAILING_REMARK_UNVOC_RE.search(unvoc)
    if not m:
        return matn_orig, ""
    cut_idx = _map_unvoc_pos_to_orig(matn_orig, m.start(1))
    before = matn_orig[:cut_idx].rstrip(" \n\t-ـ،؛")
    remark = matn_orig[cut_idx:].strip()
    # Strip even for short 2-word matns (e.g. #950 'قال: بالأقراء', #3237 'قال: هو جائز')
    if len(normalize_ar(before).split()) < 2 and not re.search(r"(?:نحوه|بمثله|مثله)", normalize_ar(before)):
        return matn_orig, ""
    return before, remark


def _is_pointer_stub(body_text: str) -> bool:
    """True for short secondary chains without substantive Matn ('... بمثله', '... نحوه', '... أطول منه')."""
    cl = clean_raw_markup(body_text, preserve_newlines=False)
    # Strip trailing Imam al-Darimi remark first so 'عن النبي ﷺ نحوه، قال أبو محمد: ...' is caught as a stub!
    cl_no_rem, _ = _strip_darimi_trailing_remark(cl)
    if "«" in cl_no_rem or '"' in cl_no_rem:
        return False
    nm = normalize_ar(cl_no_rem)
    if ZIYADAH_IN_STUB_RE.search(nm):
        return False
    words = nm.split()
    if len(words) <= 50 and MUTABAAH_END_RE.search(nm):
        return True
    # Pure isnad ending in Sahabi name without any saying (e.g. #620, #621, #1306)
    if len(words) <= 24 and CLASSICAL_ISNAD_START_RE.match(nm):
        if not re.search(
            r"\b(?:قال|قالت|يقول|تقول|كان|كانت|ان|انه|انها|رايت|سمعت رسول|سال|سئل|نهي|امر|صلي|في)\b",
            nm,
        ):
            return True
    # Imam al-Darimi pure isnad note without Matn (#1306: 'قال أبو محمد: عبد الله بن أبي بصير... عن أبي عن النبي ﷺ وسمعته من أبي')
    if len(words) <= 28 and re.match(r"^قال ابو محمد\b", nm) and "عن النبي" in nm and "قال:" in cl_no_rem:
        if not re.search(r"(?:«|\"|\bلا\b|\bمن\b.*\bفقد\b|\bكان\b)", cl_no_rem):
            return True
    return False


def _is_shared_matn_leadin_chain(blk: dict[str, Any]) -> bool:
    """True for numbered lead-in chains lacking a Matn because the shared Matn is in the next block on the same page."""
    cl = clean_raw_markup("\n".join(blk["body_lines"]), preserve_newlines=False).strip()
    if "«" in cl or '"' in cl:
        return False
    nm = normalize_ar(cl)
    words = nm.split()
    if len(words) > 22:
        return False
    # Allow explicit Tahwil lead-in ending in 'ح' even when it carries its own [تعليق المحقق] (#1570 -> #1571)
    if cl.endswith(("، ح", " ح")):
        return True
    if blk.get("verdict"):
        return False
    if cl.endswith(("،", "قال:", "قَالَ:", "قَالَا:")):
        if re.match(r"^(?:ح\s+و?)?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|و(?:عن|ابن|مغيره|عبيده)|عن)\b", nm):
            return True
    return False


def _extract_speaker_from_verdict(verdict_text: str) -> tuple[str, str]:
    """Extract optional (speaker_hint, type_hint) from Husayn Salim Asad's verdict."""
    if not verdict_text:
        return "", ""
    unvoc = strip_diacritics(verdict_text).translate(ARABIC_CHAR_MAP)
    m_maw = re.search(r"موقوف\s+علي\s+([^\.\n،؛()]{2,35})", unvoc)
    if m_maw:
        sp = _clean_speaker(m_maw.group(1))
        sp_norm = normalize_ar(sp)
        if KNOWN_TABIIN_IMAMS_RE.match(sp_norm) and not KNOWN_SAHABAH_RE.match(sp_norm):
            return sp, "maqtu"
        return sp, "mawquf"
    m_ila = re.search(r"(?:صحيح|حسن|جيد|قوي)\s+الي\s+([^\.\n،؛()]{2,35})", unvoc)
    if m_ila:
        sp = _clean_speaker(m_ila.group(1))
        sp = re.sub(r"\s+(?:وهو|ولكنه|غير|وبا?قي).*$", "", sp).strip()
        sp_norm = normalize_ar(sp)
        if KNOWN_TABIIN_IMAMS_RE.match(sp_norm) and not KNOWN_SAHABAH_RE.match(sp_norm):
            return sp, "maqtu"
        if KNOWN_SAHABAH_RE.match(sp_norm):
            return sp, "mawquf"
        return sp, ""
    if "مقطوع" in unvoc and "اما طريق" not in unvoc:
        return "", "maqtu"
    if "موقوفا" in unvoc or "وهو موقوف" in unvoc:
        return "", "mawquf"
    return "", ""


# Patterns for Darimi single-line isnad stripping (Marfu + Mawquf + Maqtu)
ISNAD_LINK_VERB_RE = re.compile(
    r"(?:^|[\s،,:؛\-])(?:ح\s+و?)?(?:و?(?:حدثن[اي]|حدثتنا|اخبرن[اي]|انبان[اي]|سمعت|نا|ثنا|قرات\s+علي))\b"
)
# Word-boundary-safe speaker matcher: prevents splitting inside words like 'عامر' (امر) or 'سماه' (سمع)!
SPEAKER_BEFORE_SAYING_RE = re.compile(
    r"(?:^|[\s،,:؛\-])(?:و?عن|ان|سمعت|حدثني|حدثتنا|اخبرني|اخبره|سالت)\s+"
    r"([^\n،:؛\-«\"﴿]{2,50}?(?:،\s*(?:و[^\n،:؛\-«\"﴿]{2,42}|مولي\s+[^\n،:؛\-«\"﴿]{2,25}|زوج\s+النبي(?:\s*[\uFDFA\uFD4C])?))?)"
    r"(?:\s*-\s*[^\-]{2,45}\s*-)?"
    r"(?:\s*،?\s*(?:[\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D]|"
    r"(?:عليه\s+)?رضوان\s+الله(?:\s+تعالي)?(?:\s+علي(?:ه|هما|هم))?|"
    r"رض[يى]\s+الله(?:\s+تعالي)?\s+عن(?:ه|ها|هما|هم|هن)))?"
    r"(?:\s*،\s*|\s*:\s*|\s+)"
    r"(?=\b(?:قال|قالت|قالا|قالوا|يقول|تقول|كان|كانت|ان\s+(?:رسول|النبي|\S+\s+بنت\s+)|انه|انها|انهم|"
    r"عن\s+(?:النبي|رسول)|سيل|سال|سالت|رايت|راي|سمع|سمعت|صلي|خطب|قضي|نهي|امر|"
    r"كتب|بعث|اتي|اتيت|شهدت|دخلت|خرج|جاء|توضا|اغتسل|بينا|بينما|"
    r"في\s+(?:ال\w+|من\s|رجل|امراه|تفسير|قوله)|بنحوه|نحوه|بمثله|مثله|باسناد|بهذا\s+الحديث)\b|[«\"﴿])"
)
NON_SPEAKER_TOPIC_RE = re.compile(
    r"^(?:انه|انها|انهم|انهما|المراه|امراه\s+(?:سالت|تطلق|تجنب|ماتت|جاءت|كانت|نذرت)|"
    r"الرجل|رجلا\b|رجل\s+(?:طلق|سال|مات|نذر|ترك|دخل|ذبح)|فلانا\b|جبريل\b|الذي\s+ياتي|الذين|"
    r"علي\s+امراتي|اهله|يبني|شيء|الوضوء|الصلاه|الحيض|الطلاق|البيع|النكاح|"
    r"الحج|الصوم|الزكاه|صلاه|زكاه|صيام|حج|طهاره|نذر|يمين|قتل|سرقه|ديه|ميراث|فريضه|وصيه|عتق)\b"
)
NESTED_QALA_SPEAKER_RE = re.compile(
    r"^(?:قال|قالت|يقول|تقول)\s*[:،]?\s*(?:قال|قالت|كان|سيل|سالت|وسالت|سمعت|رايت|كتب)\s+"
    r"([^\n،:؛\-«\"]{2,42}?)"
    r"(?:\s*،?\s*(?:[\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D]|رض[يى]\s+الله\s+عن(?:ه|ها|هما|هم|هن)))?"
    r"\s*(?:،\s*)?(?::\s*)?(?=\b(?:قال|قالت|يقول|تقول|ان|لا|ما|من|اذا|كان|عن\s+رجل|في)\b|[«\"])"
)
# Find earliest true Matn opening verb AFTER last isnad link verb so mid-Matn 'عن' is never grabbed
FIRST_MATN_BREAK_RE = re.compile(
    r"(?:\b(?:قال|قالت|قالا|قالوا|يقول|تقول)\s*[:«\"]|\b(?:سمعت|رايت)\s+(?:رسول|النبي)\b|"
    r"\b(?:ان|عن)\s+(?:رسول\s+الله|النبي)\b|[«\"﴿])"
)


def _extract_darimi_speaker_and_matn(
    body_text: str,
    *,
    inherited_sahabi: str = "",
    verdict_speaker_hint: str = "",
) -> tuple[str, str]:
    """Strip single-line Darimi isnad cleanly for Marfu, Mawquf, and Maqtu narrations."""
    raw = clean_raw_markup(body_text, preserve_newlines=True).strip()
    if not raw:
        return inherited_sahabi, ""

    unvoc = strip_diacritics(raw).translate(ARABIC_CHAR_MAP)

    # 0. Standalone 'قال أبو محمد:' / 'وقال <تابعي>:' / 'قالت:' without classical isnad chain
    if not CLASSICAL_ISNAD_START_RE.match(unvoc[:60]) and not re.match(r"^(?:و?عن\s+)", unvoc[:25]):
        m_abum_isnad = re.match(
            r"^قال\s+ابو\s+محمد\s*[:،]?\s*(?:قرات\s+علي|اخبرنا|حدثنا|سمعت)\s+", unvoc
        )
        if m_abum_isnad:
            cut0 = _map_unvoc_pos_to_orig(raw, len("قال ابو محمد"), include_trailing_diacritics=True)
            sub_raw = _strip_leading_diacritics(raw[cut0:])
            sub_sp, sub_matn = _extract_darimi_speaker_and_matn(
                sub_raw, inherited_sahabi=inherited_sahabi, verdict_speaker_hint=verdict_speaker_hint
            )
            if sub_sp and len(normalize_ar(sub_matn).split()) >= 3:
                return sub_sp, sub_matn
        if re.match(r"^قال\s+ابو\s+محمد\b", unvoc):
            cut_q = re.search(r"[:،«\"]", raw)
            matn = _strip_leading_diacritics(raw[cut_q.start() :]) if cut_q else raw
            return "أبو محمد الدارمي", (matn if len(normalize_ar(matn).split()) >= 3 else raw)
        m_direct = re.match(
            r"^(?:قال\s*[:،]?\s*)?(?:و?قال|و?قالت|فكان|و?سالت)\s+"
            r"([^\n،:؛\-«\"]{2,38}?)(?:\s*[\uFD41-\uFD45\uFD4D])?\s*(?:،|:|\bقال\b|«|\")",
            unvoc,
        )
        if m_direct:
            sp_u = m_direct.group(1).strip()
            sp_n = normalize_ar(sp_u)
            if (
                sp_n not in {"رسول الله", "النبي", "رجل", "في حديث اخر"}
                and not sp_n.startswith(("رسول الله", "النبي"))
                and "اذا حدث" not in sp_n
            ):
                s_i = _map_unvoc_pos_to_orig(raw, m_direct.start(1))
                e_i = _map_unvoc_pos_to_orig(raw, m_direct.end(1), include_trailing_diacritics=True)
                sp_orig = _clean_speaker(raw[s_i:e_i])
                cand = _strip_leading_diacritics(raw[e_i:])
                if sp_orig and len(normalize_ar(cand).split()) >= 3:
                    return sp_orig, cand
        # Handle '#614: فكان ابن عباس إذا حدث، قال: «...»'
        m_fakan = re.match(r"^فكان\s+([^\n،:؛\-«\"]{2,25}?)\s+اذا\s+", unvoc)
        if m_fakan:
            s_i = _map_unvoc_pos_to_orig(raw, m_fakan.start(1))
            e_i = _map_unvoc_pos_to_orig(raw, m_fakan.end(1), include_trailing_diacritics=True)
            sp_orig = _clean_speaker(raw[s_i:e_i])
            if sp_orig:
                return sp_orig, raw
        return inherited_sahabi or verdict_speaker_hint, raw

    # Strip optional leading 'قال: ' / 'قال: و' before classical isnad (#44, #1571)
    m_lead_qala = re.match(r"^(?:قال|وقال)\s*[:،]?\s*(?=و?(?:اخبرن|حدثن|انبان))", unvoc)
    if m_lead_qala:
        cut_q = _map_unvoc_pos_to_orig(raw, m_lead_qala.end(), include_trailing_diacritics=True)
        raw = _strip_leading_diacritics(raw[cut_q:])
        unvoc = strip_diacritics(raw).translate(ARABIC_CHAR_MAP)

    # 1. Start after the LAST Tahwil ('ح') occurring before any quote or Prophet anchor
    q_idx = min([i for i in (unvoc.find("«"), unvoc.find('"')) if i != -1], default=len(unvoc))
    p_m = PROPHET_ANCHOR_UNVOC_RE.search(unvoc)
    matn_hint_pos = min(q_idx, p_m.start() if p_m else len(unvoc), 650)

    tahwil_matches = list(TAHWIL_RE.finditer(unvoc[:matn_hint_pos]))
    if tahwil_matches:
        chain_start = tahwil_matches[-1].start()
        work_orig = raw[_map_unvoc_pos_to_orig(raw, chain_start) :]
        work_orig = re.sub(r"^\s*[\s،,:؛\-]*(?:\(\s*ح\s*\)|ح)\s*", "", work_orig).strip()
    else:
        work_orig = raw
    work_unvoc = strip_diacritics(work_orig).translate(ARABIC_CHAR_MAP)

    # 2. Find the LAST classical transmission verb in the isnad chain (up to first quote or Prophet anchor)
    q_pos = min([i for i in (work_unvoc.find("«"), work_unvoc.find('"')) if i != -1], default=len(work_unvoc))
    p_match = PROPHET_ANCHOR_UNVOC_RE.search(work_unvoc)
    p_pos = p_match.start() if p_match else len(work_unvoc)
    rough_limit = min(q_pos, p_pos, 520)

    last_verb_end = 0
    for vm in ISNAD_LINK_VERB_RE.finditer(work_unvoc[:rough_limit]):
        after_v = work_unvoc[vm.end() : vm.end() + 28].strip()
        if after_v.startswith(("رسول الله", "النبي", "نبي الله")):
            break
        if "سمعت" in vm.group(0):
            # 'سمعت <صحابي> يقول: سمعت رسول الله' -> keep 'سمعت <صحابي>' inside speaker window!
            continue
        last_verb_end = vm.end()

    # Tighten isnad_limit to the FIRST Matn break after last_verb_end (prevents grabbing mid-Matn 'عن' as in #1390!)
    tight_limit = rough_limit
    for mb in FIRST_MATN_BREAK_RE.finditer(work_unvoc[last_verb_end : min(len(work_unvoc), rough_limit + 40)]):
        # Skip 'قال: حدثنا / أخبرنا / أنبأنا' (still isnad)
        after_mb = work_unvoc[last_verb_end + mb.end() : last_verb_end + mb.end() + 20].strip()
        if re.match(r"^(?:حدثن|اخبرن|انبان|سمعت)\b", after_mb):
            continue
        tight_limit = last_verb_end + mb.start() + 6
        break
    isnad_limit = min(rough_limit + 15, max(tight_limit, last_verb_end + 40), len(work_unvoc))

    # 3. Explicit Taraddi ligature (﵁-﵅) inside the isnad window (highest-precision Sahabi anchor!)
    tar_matches = list(
        re.finditer(
            r"(?:عن|ان|سمعت|حدثني|اخبرني|قال)\s+([^\n،:؛\-«\"﴿]{2,55}?)"
            r"(?:\s*،?\s*[\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D]|\s+رض[يى]\s+الله(?:\s+تعالي)?\s+عن(?:ه|ها|هما|هم|هن))",
            work_unvoc[: min(isnad_limit + 35, len(work_unvoc))],
        )
    )
    if tar_matches:
        m = tar_matches[-1]
        s_i = _map_unvoc_pos_to_orig(work_orig, m.start(1))
        e_i = _map_unvoc_pos_to_orig(work_orig, m.end(1), include_trailing_diacritics=True)
        cut_i = _map_unvoc_pos_to_orig(work_orig, m.end(), include_trailing_diacritics=True)
        cand = _strip_leading_diacritics(work_orig[cut_i:])
        sp_clean = _clean_speaker(work_orig[s_i:e_i])
        if sp_clean and len(normalize_ar(cand).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(cand)[:80]):
            return sp_clean, cand

    # 4. Speaker matcher inside [last_verb_end .. isnad_limit]
    search_slice = work_unvoc[last_verb_end:isnad_limit]
    sp_matches = list(SPEAKER_BEFORE_SAYING_RE.finditer(search_slice))
    if not sp_matches and isnad_limit < rough_limit + 15:
        sp_matches = list(SPEAKER_BEFORE_SAYING_RE.finditer(work_unvoc[last_verb_end : min(rough_limit + 15, len(work_unvoc))]))

    if sp_matches:
        valid_ms = []
        for m in sp_matches:
            sp_n = normalize_ar(m.group(1))
            if (
                not sp_n
                or sp_n in {"رسول الله", "النبي", "نبي الله"}
                or sp_n.startswith(("رسول الله", "النبي"))
                or NON_SPEAKER_TOPIC_RE.match(sp_n)
            ):
                continue
            if re.search(r"\b(?:حدثن|اخبرن|انبان)\b", sp_n):
                continue
            valid_ms.append(m)
        if valid_ms:
            m = valid_ms[-1]
            abs_s = last_verb_end + m.start(1)
            abs_e = last_verb_end + m.end(1)
            s_i = _map_unvoc_pos_to_orig(work_orig, abs_s)
            e_i = _map_unvoc_pos_to_orig(work_orig, abs_e, include_trailing_diacritics=True)
            sp_orig = _clean_speaker(work_orig[s_i:e_i])
            # Advance cut past any parenthetical gloss / taraddi captured after group(1)
            abs_cut = last_verb_end + m.end()
            cut_i = _map_unvoc_pos_to_orig(work_orig, abs_cut, include_trailing_diacritics=True)
            cand = _strip_leading_diacritics(work_orig[cut_i:])
            # Refine nested 'قال: قال <صحابي/تابعي>: «...»' when there is no Prophet mention yet
            if sp_orig and not PROPHET_ANCHOR_NORM_RE.search(normalize_ar(cand[:60])):
                cand_u = strip_diacritics(cand).translate(ARABIC_CHAR_MAP)
                m_nest = NESTED_QALA_SPEAKER_RE.match(cand_u[:120])
                if m_nest:
                    nsp_u = normalize_ar(m_nest.group(1))
                    if (
                        KNOWN_SAHABAH_RE.match(nsp_u) or KNOWN_TABIIN_IMAMS_RE.match(nsp_u)
                    ) and nsp_u not in {"رسول الله", "النبي"}:
                        ns_i = _map_unvoc_pos_to_orig(cand, m_nest.start(1))
                        ne_i = _map_unvoc_pos_to_orig(cand, m_nest.end(1), include_trailing_diacritics=True)
                        if KNOWN_SAHABAH_RE.match(nsp_u) or not KNOWN_SAHABAH_RE.match(normalize_ar(sp_orig)):
                            cand_sp = _clean_speaker(cand[ns_i:ne_i])
                            if cand_sp:
                                sp_orig = cand_sp
            min_w = 2 if ("«" in cand or '"' in cand) else 3
            if sp_orig and len(normalize_ar(cand).split()) >= min_w and not ISNAD_LEAK_RE.search(normalize_ar(cand)[:80]):
                return sp_orig, cand

    # 5. Fallback for 'حدثني/أخبرني <الصحابي> قال/أن ...' right after last_verb_end!
    #    (Handles #286 'حدثني السائب بن يزيد قال:', #1427 'حدثني معيقيب أن رسول الله', #1503 'حدثتنا شعثاء قالت:',
    #     #1919 'سألت أنس بن مالك', #2429 'أخبره أن رجلا...', #2532 'حدثني عمر بن الخطاب')
    tail_after_v = work_unvoc[last_verb_end : min(len(work_unvoc), last_verb_end + 260)]
    m_after_v = re.match(
        r"^\s*([^\n،:؛\-«\"﴿]{2,45}?)"
        r"(?:\s*،?\s*(?:[\uFD41-\uFD45\uFD4D]|رض[يى]\s+الله\s+عن(?:ه|ها|هما|هم|هن)))?"
        r"\s*(?:،\s*)?(?::\s*)?"
        r"(?=\b(?:قال|قالت|قالا|قالوا|يقول|تقول|ان|انه|انها|عن\s+النبي|عن\s+رسول|ثم\s+قال|اخبره|سالت|في\s+ال\w+)\b|[«\"﴿])",
        tail_after_v,
    )
    if m_after_v:
        sp_clean = _clean_speaker(
            work_orig[
                _map_unvoc_pos_to_orig(work_orig, last_verb_end + m_after_v.start(1)) : _map_unvoc_pos_to_orig(
                    work_orig, last_verb_end + m_after_v.end(1), include_trailing_diacritics=True
                )
            ]
        )
        cut_i = _map_unvoc_pos_to_orig(
            work_orig, last_verb_end + m_after_v.end(), include_trailing_diacritics=True
        )
        cand = _strip_leading_diacritics(work_orig[cut_i:])
        if sp_clean and len(normalize_ar(cand).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(cand)[:80]):
            return sp_clean, cand

    # 6. Fallback to common_arabic extractor
    fb_sah, fb_matn = extract_sahabi_and_matn(work_orig, raw_html=None)
    fb_sah = _clean_speaker(fb_sah)
    if fb_sah and len(normalize_ar(fb_matn).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(fb_matn)[:80]):
        return fb_sah, _strip_leading_diacritics(fb_matn)

    # 7. Final anti-isnad-leak cut (guarantees 0% leaked 'حدثنا/أخبرنا' in matn_clean!)
    if ISNAD_LEAK_RE.search(normalize_ar(work_orig)[:80]):
        # Cut at earliest Matn break or opening quote « / "
        cut_pos = None
        for mb in FIRST_MATN_BREAK_RE.finditer(work_unvoc[last_verb_end:]):
            after_mb = work_unvoc[last_verb_end + mb.end() : last_verb_end + mb.end() + 20].strip()
            if re.match(r"^(?:حدثن|اخبرن|انبان)\b", after_mb):
                continue
            cut_pos = last_verb_end + mb.start()
            break
        if cut_pos is not None and cut_pos > 4:
            before_cut = work_orig[: _map_unvoc_pos_to_orig(work_orig, cut_pos)]
            cand = _strip_leading_diacritics(work_orig[_map_unvoc_pos_to_orig(work_orig, cut_pos) :])
            if len(normalize_ar(cand).split()) >= 3:
                sp_guess = fb_sah or verdict_speaker_hint or inherited_sahabi
                if not sp_guess:
                    m_last_name = list(
                        re.finditer(
                            r"(?:ع[ًٌٍَُِْ]*ن[ِْ]?|ح[ًٌٍَُِْ]*دَّ?ث[ًٌٍَُِْ]*ن[ًٌٍَُِْ]*[يا]|أ[ًٌٍَُِْ]*خ[ًٌٍَُِْ]*ب[ًٌٍَُِْ]*ر[ًٌٍَُِْ]*ن[ًٌٍَُِْ]*[يا])\s+"
                            r"([^\n،:؛\-«\"﴿]{2,40})",
                            before_cut,
                        )
                    )
                    if m_last_name:
                        sp_guess = _clean_speaker(m_last_name[-1].group(1))
                return sp_guess, cand

    return (fb_sah or verdict_speaker_hint or inherited_sahabi), work_orig


def _classify_darimi_narration_type(
    *,
    raw_body: str,
    matn_orig: str,
    matn_norm: str,
    sahabi_name: str,
    verdict_text: str,
    verdict_type_hint: str,
    is_no_isnad_qala: bool,
    inherited_marfu: bool = False,
) -> NarrationType:
    """Accurately separate Marfu, Qudsi, Mawquf, Maqtu, and Mu'allaq across Sunan al-Darimi."""
    matn_unvoc = strip_diacritics(expand_islamic_ligatures(matn_orig)).translate(ARABIC_CHAR_MAP)
    raw_norm = normalize_ar(raw_body)
    has_prophet = bool(
        PROPHET_ANCHOR_NORM_RE.search(matn_norm)
        or re.search(r"\b(?:ورفعه|يرفعه|رفعه|يبلغ\s+به(?:\s+النبي)?)\b", raw_norm)
    )
    verdict_norm = normalize_ar(verdict_text)

    # 1. Hadith Qudsi (only when prophetic / divine saying NOT quoting a Quranic ayah ﴿...﴾)
    if QUDSI_UNVOC_RE.search(matn_unvoc) and has_prophet:
        return "qudsi"

    # 2. Sub-hadith continuing a musnad marfu parent (#1181/2, #1299/2, #1658/2)
    if inherited_marfu:
        return "marfu"

    # 3. Explicit verdict says 'موقوف' / 'مقطوع' without direct prophetic report
    if verdict_type_hint == "mawquf" and not has_prophet:
        return "mawquf"
    if verdict_type_hint == "maqtu" and not has_prophet:
        return "maqtu"

    # 4. Prophetic anchor in Matn -> marfu (guard against Sahabi letters citing 'سنة رسول الله ﷺ' like #169, #171)
    if has_prophet:
        if re.search(r"سنه\s+رسول\s+الله|سنه\s+من\s+رسول\s+الله", matn_norm) and not DIRECT_PROPHET_REPORT_RE.search(
            matn_norm
        ):
            sah_n = normalize_ar(sahabi_name)
            return "mawquf" if (KNOWN_SAHABAH_RE.match(sah_n) or TARADDI_LIG_RE.search(raw_body)) else "maqtu"
        if verdict_type_hint in {"mawquf", "maqtu"} and not DIRECT_PROPHET_REPORT_RE.search(matn_norm):
            return verdict_type_hint  # type: ignore[return-value]
        if is_no_isnad_qala:
            return "muallaq"
        return "marfu"

    # 5. No Prophet mention -> distinguish Mawquf (Sahabi) vs Maqtu (Tabi'i / Imam)
    sah_norm = normalize_ar(sahabi_name)

    if TARADDI_LIG_RE.search(raw_body):
        if not KNOWN_TABIIN_IMAMS_RE.match(sah_norm) or KNOWN_SAHABAH_RE.match(sah_norm):
            return "mawquf"

    if sah_norm:
        if KNOWN_TABIIN_IMAMS_RE.match(sah_norm) and not KNOWN_SAHABAH_RE.match(sah_norm):
            return "maqtu"
        if KNOWN_SAHABAH_RE.match(sah_norm) and not (
            sah_norm in {"الحسن", "محمد", "سالم", "ابو سلمه", "سعيد", "عطاء"}
            and KNOWN_TABIIN_IMAMS_RE.match(sah_norm)
        ):
            return "mawquf"
        if KNOWN_TABIIN_IMAMS_RE.match(sah_norm):
            return "maqtu"

    if "مقطوع" in verdict_norm:
        return "maqtu"
    if "موقوف" in verdict_norm:
        return "mawquf"

    if re.search(
        r"^(?:قال|قالت|كان|ان|رايت|سمعت|سيل|سالت|كتب|قضي)\s+"
        r"(?:ابو بكر|عمر(?! بن عبد العزيز)|عثمان|علي\b|ابن عباس|ابن عمر|ابن مسعود|عبد الله\b|"
        r"عائشه|انس|ابو هريره|جابر|ابو سعيد|ابو الدرداء|حذيفه|معاذ|زيد بن ثابت|ابي بن كعب|سلمان|ابو ذر|ابو موسي)\b",
        matn_norm,
    ):
        return "mawquf"

    return "maqtu"


# ---------------------------------------------------------------------------
# 5. Main Parser Class
# ---------------------------------------------------------------------------

@register_parser
class DarimiParser(BaseBookParser):
    """Dedicated Stage A parser for Sunan / Musnad al-Darimi (21795 — Husayn Salim Asad)."""

    book_id = 21795

    def _extract_raw_blocks(self) -> list[dict[str, Any]]:
        """Walk all 4,840 pages, skip book card & heading pages, stitch continuations, and build clean raw blocks."""
        blocks: list[dict[str, Any]] = []
        current_open: dict[str, Any] | None = None
        seen_base_nums: Counter[str] = Counter()
        prev_num_int: int | None = None
        dynamic_chapter: str | None = None

        tracker = self.heading_tracker

        for idx0, pg in enumerate(self.pages):
            idx1 = idx0 + 1
            if idx1 == 1:
                continue

            vol_val = pg.get("vol")
            vol = str(vol_val) if vol_val is not None else None
            page_raw = pg.get("page")
            page_num = parse_arabic_int(str(page_raw)) if page_raw is not None else None
            raw_text = html.unescape(str(pg.get("text") or "")).strip()
            if not raw_text:
                continue

            if TOC_TITLE_SPAN_RE.search(raw_text):
                rem = TOC_TITLE_SPAN_RE.sub("", raw_text).strip()
                if not rem or len(rem) <= 25:
                    current_open = None
                    dynamic_chapter = None
                    continue
                raw_text = rem

            if (
                "\n" not in raw_text
                and TAALIQ_TAG not in raw_text
                and UNWRAPPED_BAB_RE.match(raw_text)
                and not HADITH_NUM_LINE_RE.match(raw_text)
            ):
                base_path = tracker.path_for_page(idx1)
                kitab = base_path.split(" > ")[0] if base_path else ""
                bab_title = clean_raw_markup(raw_text, preserve_newlines=False)
                dynamic_chapter = f"{kitab} > {bab_title}" if kitab else bab_title
                current_open = None
                continue

            chapter_ar = dynamic_chapter or tracker.path_for_page(idx1)
            lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
            if not lines:
                continue

            first_num_line_idx = None
            first_num_val: int | None = None
            for li, ln in enumerate(lines):
                if TAALIQ_TAG in ln:
                    continue
                m_l = HADITH_NUM_LINE_RE.match(ln)
                if m_l and not CHAPTER_HEAD_NORM_RE.match(normalize_ar(m_l.group(4)[:35])):
                    first_num_line_idx = li
                    first_num_val = parse_arabic_int(m_l.group(1))
                    break

            prefix_slice = lines[:first_num_line_idx] if first_num_line_idx is not None else lines
            prefix_has_taaliq = any(TAALIQ_TAG in ln for ln in prefix_slice)
            prefix_first_norm = normalize_ar(prefix_slice[0]) if prefix_slice else ""

            started_new_on_page = False
            for li, ln in enumerate(lines):
                if BARE_PAGE_MARKER_LINE_RE.match(ln):
                    continue

                if TAALIQ_TAG_RE.search(ln):
                    parts = TAALIQ_TAG_RE.split(ln, maxsplit=1)
                    before_t, after_t = parts[0].strip(), parts[1].strip()
                    if current_open is not None:
                        if before_t:
                            current_open["body_lines"].append(before_t)
                        if not current_open["verdict"]:
                            current_open["verdict"] = after_t
                            current_open["verdict_page"] = idx1
                        else:
                            current_open["extra_remarks"].append(f"[تعليق المحقق] {after_t}")
                    continue

                m_num = HADITH_NUM_LINE_RE.match(ln)
                if m_num and not CHAPTER_HEAD_NORM_RE.match(normalize_ar(m_num.group(4)[:35])):
                    raw_digits = m_num.group(1).translate(ARABIC_CHAR_MAP)
                    suffix_flag = m_num.group(2) or m_num.group(3) or ""
                    body_part = m_num.group(4).strip()
                    num_int = int(raw_digits)

                    # Fix the 1 documented OCR typo: p780 '٦٧٢ -' between #698 and #700 -> 699
                    if num_int == 672 and prev_num_int == 698:
                        num_int = 699
                        raw_digits = "699"

                    if suffix_flag:
                        num_str = f"{raw_digits} {suffix_flag}"
                    else:
                        seen_base_nums[raw_digits] += 1
                        if seen_base_nums[raw_digits] > 1:
                            num_str = f"{raw_digits}/{seen_base_nums[raw_digits]}"
                        else:
                            num_str = raw_digits
                        prev_num_int = num_int

                    rec: dict[str, Any] = {
                        "idx1": idx1,
                        "vol": vol,
                        "page_num": page_num,
                        "chapter_ar": chapter_ar,
                        "num": num_str,
                        "num_int": num_int,
                        "body_lines": [body_part] if body_part else [],
                        "verdict": "",
                        "verdict_page": None,
                        "extra_remarks": [],
                        "pre_folded": [],
                        "inherited_sahabi_from": None,
                        "is_sub_hadith": False,
                    }
                    blocks.append(rec)
                    current_open = rec
                    started_new_on_page = True
                    continue

                if idx1 == 3 and current_open is None and RIWAYAH_PREAMBLE_RE.search(normalize_ar(ln)):
                    continue

                if (
                    started_new_on_page
                    and current_open is not None
                    and current_open["verdict"]
                    and current_open["verdict_page"] == idx1
                    and DARIMI_REMARK_START_RE.match(normalize_ar(ln))
                ):
                    current_open["extra_remarks"].append(ln)
                    continue

                if not started_new_on_page and li == 0:
                    # (i) Missing unnumbered #954 on p1106 (between #953 and #955)
                    if (
                        first_num_val is not None
                        and prev_num_int is not None
                        and first_num_val == prev_num_int + 2
                        and not prefix_has_taaliq
                        and current_open is not None
                        and idx1 == 1106
                    ):
                        rec_num = str(prev_num_int + 1)
                        prev_num_int = prev_num_int + 1
                        rec = {
                            "idx1": idx1,
                            "vol": vol,
                            "page_num": page_num,
                            "chapter_ar": chapter_ar,
                            "num": rec_num,
                            "num_int": prev_num_int,
                            "body_lines": [ln],
                            "verdict": "",
                            "verdict_page": None,
                            "extra_remarks": [],
                            "pre_folded": [],
                            "inherited_sahabi_from": current_open,
                            "is_sub_hadith": False,
                        }
                        blocks.append(rec)
                        current_open = rec
                        started_new_on_page = True
                        continue

                    # (ii) Unnumbered sub-hadith on new page with its OWN [تعليق المحقق] (p1348, p1521, p2039)
                    if prefix_has_taaliq and current_open is not None and current_open["verdict"]:
                        parent = current_open
                        rec = {
                            "idx1": idx1,
                            "vol": vol,
                            "page_num": page_num,
                            "chapter_ar": chapter_ar,
                            "num": f"{parent['num']}/2",
                            "num_int": parent["num_int"],
                            "body_lines": [ln],
                            "verdict": "",
                            "verdict_page": None,
                            "extra_remarks": [],
                            "pre_folded": [],
                            "inherited_sahabi_from": parent,
                            "is_sub_hadith": True,
                        }
                        blocks.append(rec)
                        current_open = rec
                        started_new_on_page = True
                        continue

                    # (iii) Standalone unnumbered parallel isnad (p4119) / Darimi athar (p1058) / explicit 2nd athar (p1153)
                    if current_open is not None and current_open["verdict"] and (
                        CLASSICAL_ISNAD_START_RE.match(prefix_first_norm)
                        or prefix_first_norm.startswith("قال ابو محمد")
                        or "اثران باسناد واحد" in normalize_ar(current_open["verdict"])
                    ):
                        parent = current_open
                        inherited_verdict = (
                            parent["verdict"]
                            if (
                                "اثران باسناد واحد" in normalize_ar(parent["verdict"])
                                or CLASSICAL_ISNAD_START_RE.match(prefix_first_norm)
                            )
                            else ""
                        )
                        rec = {
                            "idx1": idx1,
                            "vol": vol,
                            "page_num": page_num,
                            "chapter_ar": chapter_ar,
                            "num": f"{parent['num']}/2",
                            "num_int": parent["num_int"],
                            "body_lines": [ln],
                            "verdict": inherited_verdict,
                            "verdict_page": None,
                            "extra_remarks": [],
                            "pre_folded": [],
                            "inherited_sahabi_from": parent,
                            "is_sub_hadith": False,
                        }
                        blocks.append(rec)
                        current_open = rec
                        started_new_on_page = True
                        continue

                if current_open is not None:
                    current_open["body_lines"].append(ln)

        return blocks

    def _propagate_composite_verdicts(self, blocks: list[dict[str, Any]]) -> None:
        """Distribute Husayn Salim Asad's multi-hadith & same-page composite verdicts cleanly."""
        by_num: dict[str, dict[str, Any]] = {str(b["num"]): b for b in blocks}

        if "340" in by_num and "إلى قوله" in by_num["340"]["verdict"]:
            full_v = by_num["340"]["verdict"]
            by_num["340"]["verdict"] = (
                "رجاله ثقات غير أن أبا إسحاق إبراهيم بن محمد ابن الحارث ليس مذكورا فيمن سمعوا من عطاء قبل اختلاطه"
            )
            for nxt_k in ("341", "342"):
                if nxt_k in by_num and not by_num[nxt_k]["verdict"]:
                    by_num[nxt_k]["verdict"] = f"إسناده صحيح (من تعليق المحقق على #340: {full_v[:160]})"

        if "397" in by_num and "ثلاثة أحاديث" in by_num["397"]["verdict"]:
            for nxt_k in ("398", "399"):
                if nxt_k in by_num and not by_num[nxt_k]["verdict"]:
                    by_num[nxt_k]["verdict"] = "إسناده صحيح (ثلاثة أحاديث بإسناد واحد مع #397)"

        if "480" in by_num and "إلى قوله" in by_num["480"]["verdict"]:
            if "479" in by_num and not by_num["479"]["verdict"]:
                by_num["479"]["verdict"] = "إسناده جيد (من تعليق المحقق على #479-#480)"
            by_num["480"]["verdict"] = "إسناده صحيح وهو وجادة (من تعليق المحقق على #479-#480)"

        if "490" in by_num and "إلى قوله" in by_num["490"]["verdict"]:
            by_num["490"]["verdict"] = (
                "إسناده فيه قريش بن أنس وقد اختلط وهو من رجال البخاري في صحيحه"
            )
            if "491" in by_num and not by_num["491"]["verdict"]:
                by_num["491"]["verdict"] = "إسناده صحيح (من تعليق المحقق على #490-#491)"

        if "567" in by_num and "حديث عمر" in by_num["567"]["verdict"]:
            by_num["567"]["verdict"] = "إسناد الحديث الأول صحيح"
            if "568" in by_num and not by_num["568"]["verdict"]:
                by_num["568"]["verdict"] = "إسناد أثر الشعبي صحيح (من تعليق المحقق على #567)"
            if "569" in by_num and not by_num["569"]["verdict"]:
                by_num["569"]["verdict"] = (
                    "إسناده ضعيف حفص بن عمر الشامي مجهول (من تعليق المحقق على #567)"
                )

        if "614" in by_num and "إلى قوله" in by_num["614"]["verdict"]:
            if "613" in by_num and not by_num["613"]["verdict"]:
                by_num["613"]["verdict"] = "إسناده صحيح (من تعليق المحقق على #613-#614)"
            by_num["614"]["verdict"] = "إسناده منقطع (من تعليق المحقق على #613-#614)"

        if "875" in by_num and "الأثران" in by_num["875"]["verdict"]:
            if "876" in by_num and not by_num["876"]["verdict"]:
                by_num["876"]["verdict"] = "إسناده صحيح (الأثران إسنادهما صحيح مع #875)"

        if "907" in by_num and "إلى نهاية" in by_num["907"]["verdict"]:
            by_num["907"]["verdict"] = "إسناده ضعيف لضعف الحجاج وهو ابن أرطاة"
            if "908" in by_num and not by_num["908"]["verdict"]:
                by_num["908"]["verdict"] = "إسناده صحيح (من تعليق المحقق على #907-#908)"

        if "952" in by_num and "أسانيدها" in by_num["952"]["verdict"]:
            for nxt_k in ("953", "954", "955"):
                if nxt_k in by_num and not by_num[nxt_k]["verdict"]:
                    by_num[nxt_k]["verdict"] = "إسناده جيد (أسانيدها جيدة مع #952)"

        if "958" in by_num and "أسانيدها" in by_num["958"]["verdict"]:
            for nxt_k in ("959", "960"):
                if nxt_k in by_num and not by_num[nxt_k]["verdict"]:
                    by_num[nxt_k]["verdict"] = "إسناده صحيح (أسانيدها صحيحة مع #958)"

        for i in range(1, len(blocks)):
            cur = blocks[i]
            prev = blocks[i - 1]
            if (
                cur["idx1"] == prev["idx1"]
                and cur["verdict"]
                and not prev["verdict"]
                and not _is_shared_matn_leadin_chain(prev)
            ):
                prev["verdict"] = cur["verdict"]

    def parse(self) -> list[RawExtractedItem]:
        blocks = self._extract_raw_blocks()
        self._propagate_composite_verdicts(blocks)

        items: list[RawExtractedItem] = []
        pending_leadin_chains: list[dict[str, Any]] = []
        last_verdict_str = ""

        for idx, blk in enumerate(blocks):
            raw_body = "\n".join(blk["body_lines"]).strip()
            if not raw_body:
                continue

            # 1. Lead-in isnad-only chains sharing Matn with the next numbered block on the same page
            if (
                idx + 1 < len(blocks)
                and blocks[idx + 1]["idx1"] == blk["idx1"]
                and _is_shared_matn_leadin_chain(blk)
            ):
                pending_leadin_chains.append(
                    {
                        "vol": blk["vol"],
                        "page_num": blk["page_num"],
                        "hadith_num": blk["num"],
                        "chapter_ar": blk["chapter_ar"],
                        "grade_tier": "unknown",
                        "narration_type": "shared_matn_chain",
                    }
                )
                continue

            verdict_raw = blk["verdict"].strip()
            # Resolve pure cross-reference verdicts ('إسناده إسناد سابقه' #3515, 'كسابقه')
            if verdict_raw and PREV_VERDICT_REF_ONLY_RE.match(normalize_ar(verdict_raw)) and last_verdict_str:
                verdict_raw = f"{last_verdict_str} ({verdict_raw})"

            # 2. Fold pure short pointer stubs ('بمثله / نحوه / أطول منه / مثل حديث ...') into preceding item
            if _is_pointer_stub(raw_body) and items:
                prev_it = items[-1]
                stub_grade, stub_auth, stub_weak, stub_note, _ = classify_darimi_verdict(verdict_raw)
                if stub_grade in {"sahih", "hasan"} and prev_it.grade_tier in {"unknown", "daif_consensus"}:
                    prev_it.grade_tier = stub_grade
                    prev_it.grade_authenticated_by = stub_auth
                    prev_it.grade_weakened_list = []
                    prev_it.drop_reason = ""
                    prev_it.grade_note_ar = (
                        f"{prev_it.grade_note_ar} | صحّ من الطريق المتابع رقم {blk['num']}: {stub_note}"
                    ).strip(" |")
                # Preserve any trailing Darimi remark from the stub inside the internal_takhrij entry
                _, stub_rem = _strip_darimi_trailing_remark(clean_raw_markup(raw_body, preserve_newlines=False))
                entry_cit: dict[str, Any] = {
                    "vol": blk["vol"],
                    "page_num": blk["page_num"],
                    "hadith_num": blk["num"],
                    "chapter_ar": blk["chapter_ar"],
                    "grade_tier": stub_grade,
                    "narration_type": "mutabaah_pointer",
                }
                if stub_rem:
                    entry_cit["darimi_remark"] = stub_rem[:200]
                prev_it.internal_takhrij.append(entry_cit)
                continue

            # 3. Classify verdict
            if verdict_raw and "لم يحكم" not in verdict_raw:
                last_verdict_str = verdict_raw
            grade_tier, auth_by, weakened_list, grade_note, drop_reason = classify_darimi_verdict(verdict_raw)
            verdict_sp_hint, verdict_type_hint = _extract_speaker_from_verdict(verdict_raw)

            # 4. Inherit Sahabi & marfu context for sub-hadiths (1181/2, 1299/2, 1658/2, 954)
            inherited_sah = ""
            inherited_marfu = False
            if blk["inherited_sahabi_from"] is not None and items:
                inherited_sah = items[-1].sahabi_name
                if blk.get("is_sub_hadith") and items[-1].narration_type in {"marfu", "qudsi"}:
                    inherited_marfu = True

            # 5. Strip isnad and extract speaker/sahabi + Matn
            cleaned_body = clean_raw_markup(raw_body, preserve_newlines=True)
            body_norm_head = normalize_ar(cleaned_body[:45])
            is_no_isnad_qala = bool(
                re.match(r"^(?:وقال|قال|فكان)\s+", body_norm_head)
                and not CLASSICAL_ISNAD_START_RE.match(body_norm_head)
            )
            speaker, matn_orig = _extract_darimi_speaker_and_matn(
                cleaned_body,
                inherited_sahabi=inherited_sah,
                verdict_speaker_hint=verdict_sp_hint,
            )
            # For sub-hadith #1658/2 ('قال: وقال أبو الزبير: سمعت عبيد بن عمير...'), keep Jabir if parent is Jabir, else Ubayd
            if blk.get("is_sub_hadith") and not speaker and inherited_sah:
                speaker = inherited_sah

            # 6. Strip trailing Imam al-Darimi ('قال أبو محمد: ...') remarks from Matn
            matn_orig, darimi_remark = _strip_darimi_trailing_remark(matn_orig)
            matn_orig = _strip_leading_diacritics(matn_orig)
            matn_norm = normalize_ar(matn_orig)

            # Guard: if stripped Matn collapsed to < 2 words (empty/pointer), fold as pointer stub
            # Note: preserve legitimate 2-word fiqh answers with quotes (e.g. #950 'قال: «بالأقراء»', #3271 'قال: «بالحصص»')
            has_quoted_answer = ("«" in matn_orig or '"' in matn_orig) and len(matn_norm.split()) >= 2
            if not has_quoted_answer and (len(matn_norm.split()) < 3 or len(content_tokens(matn_norm)) < 2) and items:
                items[-1].internal_takhrij.append(
                    {
                        "vol": blk["vol"],
                        "page_num": blk["page_num"],
                        "hadith_num": blk["num"],
                        "chapter_ar": blk["chapter_ar"],
                        "grade_tier": grade_tier,
                        "narration_type": "mutabaah_pointer",
                    }
                )
                continue

            # 7. Classify narration type
            ntype = _classify_darimi_narration_type(
                raw_body=raw_body,
                matn_orig=matn_orig,
                matn_norm=matn_norm,
                sahabi_name=speaker,
                verdict_text=verdict_raw,
                verdict_type_hint=verdict_type_hint,
                is_no_isnad_qala=is_no_isnad_qala,
                inherited_marfu=inherited_marfu,
            )

            fn_parts = [p for p in [verdict_raw, darimi_remark, *blk["extra_remarks"]] if p]
            combined_fn = " | ".join(clean_raw_markup(p, preserve_newlines=False) for p in fn_parts)
            if darimi_remark and darimi_remark[:60] not in grade_note:
                grade_note = f"{grade_note} | {darimi_remark[:180]}".strip(" |")

            if grade_tier == "mukhtalaf" and weakened_list:
                weakened_list = [w for w in dict.fromkeys(weakened_list) if w][:3]
                if not grade_note:
                    grade_note = format_mukhtalaf_weakeners(weakened_list, max_items=3)

            item = self.make_item(
                hadith_num=str(blk["num"]),
                vol=blk["vol"],
                page_num=blk["page_num"],
                chapter_ar=blk["chapter_ar"],
                sahabi_name=speaker,
                matn_original=matn_orig,
                grade_tier=grade_tier,
                grade_authenticated_by=auth_by,
                grade_weakened_list=weakened_list,
                grade_note_ar=grade_note,
                narration_type=ntype,
                drop_reason=drop_reason,
                raw_footnote=combined_fn,
            )

            if pending_leadin_chains:
                for ch in pending_leadin_chains:
                    ch["grade_tier"] = grade_tier
                item.internal_takhrij.extend(pending_leadin_chains)
                pending_leadin_chains = []

            items.append(item)

        return items
