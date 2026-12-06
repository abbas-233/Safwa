"""Isolated Stage A parser for Sahih Ibn Khuzaymah (turath_id=1446, rank 14, Wave 5).

Edition: Al-Maktab al-Islami (4 vols, edited by Dr. Muhammad Mustafa al-A'zami with
verifications and comments by Shaykh Muhammad Nasir al-Din al-Albani).

Key empirical adaptations documented in 14_1446_ibn_khuzaymah_structure_report.md:
  - Skips p=1 (book riwayah preamble) and p=5117 (trailing bare Bab heading with no hadith).
  - Handles all 2,214 <span data-type='title'> tags AND all 30 unwrapped meta headings + p=3951
    by splitting lines at the first 'N -' hadith opener (recovering all 40 inside-span numbered
    entries plus unwrapped-heading entries #2025 on p=3329 and #2388 on p=3951).
  - Parses all 1,515 unclosed <s0> editor-comment blocks (including 23 no-dash '<s0>N قال...'
    and 66 multi-hadith pages), plus the 2 rare footnote separators (p=1565, p=1942).
  - Stitches ~32 unnumbered continuation pages (even after a preceding <s0> tag!) onto the
    preceding hadith's Matn; recovers standalone unnumbered hadiths (#2264 on p=3745, #2497 on
    p=4136, etc.) and embedded mu'allaqs (#2099, #2107, #2209, #2402, #2861); repairs mid-name
    split #567 (p=932); disambiguates duplicate #1693 -> 1693 & 1693/2; skips pure linguistic
    notes (p=1066, p=1067); folds bare secondary chains & pure xrefs into internal_takhrij.
  - Separates Imam Ibn Khuzaymah's trailing 'قال أبو بكر:' commentary (protecting Abu Bakr
    al-Siddiq dialogue and stripping inline parenthetical '- قال أبو بكر: هو ابن... -' glosses
    in place without truncating the Matn).
  - Uses a deterministic forward link-by-link isnad walker (_walk_isnad_chain) that never jumps
    into the middle of a narrative Matn, handles 433 Tahwil ('ح') splits and Ziyadah pointers,
    resolves family chains ('عن أبيه/جده'), and reaches ~99.8% Sahabi coverage with 0% isnad leak.
  - Applies the Triple Scholarly Verdict Matrix (Ibn Khuzaymah's Sahih condition x Al-A'zami x
    Al-Albani) with cross-ref inheritance, Matn-rescue protection, manuscript-'ساقط من الأصل'
    guard, mukhtalaf (1..3 weakeners, no tarjih), and consensus-weak quarantine (_dropped.jsonl).
"""
from __future__ import annotations

from dataclasses import dataclass, field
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

# ---------------------------------------------------------------------------
# 1. Structural & Markup Patterns (Sahih Ibn Khuzaymah 1446)
# ---------------------------------------------------------------------------

TITLE_SPAN_RE = re.compile(
    r"<span\s+data-type=['\"]title['\"][^>]*>(.*?)</span>",
    re.DOTALL | re.IGNORECASE,
)
INLINE_PAGE_MARKER_RE = re.compile(r"⦗[^⦘]*⦘")
BARE_PAGE_MARKER_LINE_RE = re.compile(r"^\s*⦗[^⦘]*⦘\s*$")
FOOTNOTE_SEP_LINE_RE = re.compile(r"^\s*_{5,}\s*$")
STAR_MARKER_RE = re.compile(r"\s*\(\s*\*+\s*\)")

HADITH_NUM_DASH_RE = re.compile(
    r"^\s*([٠-٩0-9]{1,5})\s*(?:(مكرر|م)\s*)?[-–—]\s*(.*)$"
)
S0_NUM_RE = re.compile(
    r"^\s*([٠-٩0-9]{1,5})\s*(?:[-–—]\s*|\s+)(.*)$",
    re.DOTALL,
)
S0_EDITOR_CONT_RE = re.compile(
    r"^(?:قال\s+(?:الاعظمي|الاعظي|الالباني)|قال\s*:|وقال\s+(?:الاعظمي|الالباني|تعليقا)|"
    r"فقال\s+(?:الاعظمي|الالباني)|وتعقب\s+قول|"
    r"اسناده|سنده|حديث|رجاله|صحيح|حسن|ضعيف|موقوف|مرسل|منقطع|موضوع|منكر|انظر|تعليق|تنبيه|"
    r"ترجم\s+المصنف|ساق\s+المصنف|الحديث|وهو|وهذا|ولكن|لكن|قلت|رواه|اخرجه|الظاهر\s+انه|"
    r"\(\*\)|والحديث\s+رواه)"
)
HEADING_START_RE = re.compile(r"^(?:كتاب\s+|باب\s+|جماع\s+ابواب\s+)")

BAB_SELF_RESERVATION_RE = re.compile(
    r"(?:ان\s+صح\s+الخبر|ان\s+ثبت\s+الخبر|ان\s+كان\s+الخبر\s+صحيحا|ان\s+كان\s+ثابتا|"
    r"في\s+القلب\s+من|في\s+النفس\s+من|"
    r"لا\s+اعرف\s+\S+(?:\s+\S+){0,3}\s+بعداله|"
    r"لا\s+اقف\s+علي\s+سماع|لم\s+اقف\s+هل\s+سمع|لا\s+اخال\s+[^\n]{2,35}\s+سمع)"
)

UNNUMBERED_STANDALONE_RE = re.compile(
    r"^(?:حَدَّثَنَا|حَدَّثَنِي|حَدَّثَنَاهُ|أَخْبَرَنَا|أَخْبَرَنِي|أَنْبَأَنَا|ثَنَا|ثنا|ثَنَاهُ|نَا|نا\s|نَاهُ|"
    r"قَالَ\s+أَبُو\s+بَكْرٍ\s*[:،]?\s*(?:فِي\s+خَبَرِ|وَرَوَى|رَوَاهُ))"
)
LINGUISTIC_PAGE_RE = re.compile(
    r"^قال\s*:\s*سمعت\s+(?:اليسري|احمد\s+بن\s+منصور\s+المروزي)\s+يقول\s*:\s*قال\s+النضر\b"
)

UNNUMBERED_GAP_PAGE_MAP: dict[int, str] = {
    3745: "2264",
    4136: "2497",
}

EMBEDDED_BAB_MUALLAQ_PAGES: dict[int, str] = {
    3453: "2099",
    3640: "2209",
    3975: "2402",
    4765: "2861",
}

# ---------------------------------------------------------------------------
# 2. Imam Ibn Khuzaymah Inline Commentary ('قال أبو بكر:') & Pure Xref Rules
# ---------------------------------------------------------------------------

# Inline parenthetical narrator gloss inside an isnad ('- قَالَ أَبُو بَكْرٍ: هُوَ ابْنُ أَبِي سَاسَانَ -')
PARENTHETICAL_ABUBAKR_GLOSS_RE = re.compile(
    r"\s*[-–—]\s*قَالَ\s+أَبُو\s+بَكْرٍ[^-–—\n]{2,140}[-–—]\s*"
)
# Also handle narrator gloss '- قَالَ أَبُو بَكْرِ بْنُ أَبِي مُلَيْكَةَ: ... -'
PARENTHETICAL_NARRATOR_GLOSS_RE = re.compile(
    r"\s*[-–—]\s*قَالَ\s+أَبُو\s+بَكْرِ\s+بْنُ\s+أَبِي\s+مُلَيْكَةَ[^-–—\n]{2,140}[-–—]\s*"
)

QALA_ABU_BAKR_UNVOC_RE = re.compile(r"(?:^|[\s»\"\.\،؛:!؟\-])((?:و|ف)?قال\s+ابو\s+بكر\b)")

# Strictly protects Abu Bakr al-Siddiq & narrator Abu Bakr ibn Abd al-Rahman in narratives (NEVER matches Ibn Khuzaymah's 'أنا خائف / أنا أشك / أنا استثنيت'!)
ABU_BAKR_SIDDIQ_GUARD_RE = re.compile(
    r"^(?:و|ف)?قال\s+ابو\s+بكر(?:\s+الصديق)?\s*[:،]?\s*(?:"
    r"الصديق|يا\s+رسول\s+الله|يا\s+نبي\s+الله|للنبي|لرسول\s+الله|"
    r"الصحابه\s+بابي\s+انت|بابي\s+انت|بلي\b|نعم\b|"
    r"انا(?:\s*[،,\.«»]|$)|ان\s+الله|"
    r"فذهبت\s+مع\s+ابي|فسمعت\s+عائشه|"
    r"ايها\s+الناس|الا\s+من\s+كان|لما\s+توفي|حين\s+قبض)"
)

# Leading 'قال أبو بكر:' opener (mu'allaq or secondary-chain lead-in)
LEADING_ABUBAKR_PREFIX_RE = re.compile(
    r"^(?:و\s*)?قال\s+ابو\s+بكر\s*[:،\"«\s]*"
)

MUALLAQ_OPEN_UNVOC_RE = re.compile(
    r"^(?:و\s*)?(?:قال\s+ابو\s+بكر\s*[:،\"«\s]*)?"
    r"(?:(?:قد\s+)?(?:كنت\s+)?(?:امليت|خرجت|ذكرت|ذكرنا)\s+(?:في\s+اول\s+الكتاب\s+|فيما\s+(?:مضي|قبل|تقدم)\s+)?(?:(?:خبر|حديث|اخبار)\s+|ان\s+)|"
    r"(?:و\s*)?في\s+(?:خبر|اخبار|حديث|اخبار\s+النبي|قوله)\s+|"
    r"(?:و\s*)?(?:كذلك\s+)?(?:خبر|حديث|اخبار)\s+|"
    r"(?:و\s*)?اما\s+(?:خبر|حديث)\s+|"
    r"(?:و\s*)?فاما\s+(?:خبر|حديث)\s+|"
    r"(?:و\s*)?(?:قد\s+|وهكذا\s+)?(?:روي|رواه)\s+)"
)

# Pure cross-reference or pure fiqh-deduction numbered entries (NO actual quoted Matn -> fold into internal_takhrij)
PURE_XREF_ONLY_RE = re.compile(
    r"^(?:و\s*)?(?:قال\s+ابو\s+بكر\s*[:،\"«\s]*)?"
    r"(?:"
    r"(?:قد\s+)?(?:كنت\s+)?(?:امليت|خرجت|ذكرت|ذكرنا|تقدم|مضي)\s+.*|"
    r"(?:خبر|حديث)\s+[^\n«\"]{2,75}\s+(?:قد\s+)?(?:امليته|خرجته|ذكرته)\s+.*|"
    r"هذا\s+الخبر\s+(?:عندي\s+دال|يدل)\s+علي\s+.*|"
    r"في\s+(?:اخبار|قوله)\s+[^\n]{2,180}\s+دلاله\s+علي\s+.*"
    r")$"
)

# Short pointer stubs ('... بمثله / نحوه / بهذا / فذكر الحديث / في حديث طويل' without Ziyadah)
REF_STUB_TAIL_RE = re.compile(
    r"(?:^|\s)(?:بمثله(?:\s+سواء)?|مثله(?:\s+سواء)?|نحوه(?:\s+سواء)?|بنحوه|"
    r"بمعناه|نحو\s+هذا|مثل\s+هذا|مثل\s+ذلك|بمثل\s+ذلك|بنحو\s+ذلك|"
    r"بهذا(?:\s+الاسناد(?:\s+(?:مثله|نحوه|بمثله|موقوفا|مرسلا|سواء))?|\s+الحديث(?:\s+(?:موقوفا(?:\s+غير\s+مرفوع)?|مرسلا|نحوه|مثله))?)?|"
    r"باسناده(?:\s+(?:مثله|نحوه|بمثله|ومعناه))?|"
    r"نحو\s+حديث\s+\S+(?:\s+\S+){0,3}|مثل\s+حديث\s+\S+(?:\s+\S+){0,3}|"
    r"فذكر\s+(?:نحوه|مثله|الحديث(?:\s+بتمامه|\s+بطوله)?|هذا\s+الحديث)|ساق\s+الحديث|"
    r"في\s+حديث\s+طويل|"
    r"بذلك)\s*$"
)
ZIYADAH_IN_STUB_RE = re.compile(
    r"(?:غير\s+ان|الا\s+ان|وزاد|زاد\s+فيه|وقال\s+فيه|وفيه\s*:|وفي\s+حديثه|بلفظ|ولفظه|ولم\s+يقل|«|\")"
)

# Secondary chain + Ziyadah pointer ('ثنا فلان ... بمثله، إلا أنه قال: «...»' / 'وذكر الحديث ولم يقل: «...»')
CHAIN_ZIYADAH_SPLIT_UNVOC_RE = re.compile(
    r"(?:^|[\s،,:؛])(?:بمثله|مثله|نحوه|بنحوه|بمعناه|بهذا\s+الاسناد(?:\s+مثله|\s+نحوه|\s+ونحوه)?|"
    r"باسناده(?:\s+مثله|\s+نحوه|\s+ونحوه)?|بهذا|بذلك|فذكر\s+الحديث|وذكر\s+الحديث|ذكر\s+الحديث)"
    r"(?:\s+سواء)?\s*[،,\.:؛]*\s*"
    r"((?:الا\s+انه|غير\s+انه|غير\s+ان|وزاد|زاد\s+فيه|وقال(?:\s+فيه)?|فقال|قال[او]?\s*:|"
    r"ولم\s+يقل|ولم\s+يذكر|وهو\s+متوسد|«|\").*)$",
    re.DOTALL,
)

# Imam Ibn Khuzaymah's explicit self-weakening vs self-doubt inside 'قال أبو بكر:'
# NOTE: Deliberately EXCLUDES 'لم يسند هذا الخبر غير فلان' (which notes wasl/tafarrud, NOT weakness, e.g. #14, #1440!)
IK_SELF_WEAK_RE = re.compile(
    r"(?:غلطنا\s+في\s+اخراجه|غير\s+متصل\s+الاسناد|هذا\s+الخبر\s+له\s+عله|"
    r"لا\s+يحتج\s+بمثل\s+هذه\s+الاسانيد|ليس\s+ممن\s+يجوز\s+الاحتجاج\s+بخبره|"
    r"هذا\s+عند\s+اصحابنا[^\.]{0,30}مرسل|وهم\s+في\s+رفع\s+هذا\s+الخبر|"
    r"لم\s+يسمعه\s+[^\s]{2,20}\s+(?:بن\s+\S+\s+)?من\s+|"
    r"منقطع\s+الاسناد|لا\s+يثبت\s+هذا\s+الخبر|هذا\s+خطا\s+فاحش)"
)
IK_SELF_DOUBT_RE = re.compile(
    r"(?:في\s+القلب\s+من|استثنيت\s+صحه\s+هذا\s+الخبر|ان\s+صح\s+الخبر|ان\s+ثبت\s+الخبر|"
    r"انا\s+خايف\s+ان\s+يكون|انا\s+اشك\s+في|"
    r"لا\s+ادري\s+سمع|لم\s+اقف\s+هل\s+سمع|لا\s+اعرف\s+\S+(?:\s+\S+){0,3}\s+بعداله|"
    r"اخاف\s+ان\s+يكون\s+\S+(?:\s+\S+){0,2}\s+وهم|لا\s+اظن\s+\S+\s+الا\s+وهم)"
)

TRAILING_LAFZ_NOTE_RE = re.compile(
    r"(?:[\s»\"\.\،؛])\s*(?:«|\"|\()?\s*(?:و\s*)?هذا\s+(?:لفظ\s+حديث|لفظ|حديث|ل[\u0621-\u064A]+)\s+[^\n«\"]{2,45}\s*(?:»|\"|\))?\s*\.?\s*$"
)

# ---------------------------------------------------------------------------
# 3. Triple Grading Classifier (Ibn Khuzaymah x Al-A'zami x Al-Albani)
# ---------------------------------------------------------------------------

VERDICT_OCR_FIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bقال\s+الاعظي\b"), "قال الاعظمي"),
    (re.compile(r"\bعلي\s+شرط\s+الشيحين\b"), "علي شرط الشيخين"),
    (re.compile(r"\bقد\s+توع\b"), "قد توبع"),
    (re.compile(r"\bفي\s+التفريب\b"), "في التقريب"),
    (re.compile(r"\bقي\s+التلخيص\b"), "في التلخيص"),
    (re.compile(r"\bاالمهاجر\b"), "المهاجر"),
)

MS_LACUNA_MASK_RE = re.compile(
    r"(?:ساقط\s+من\s+الاصل|سقط\s+من\s+الاصل|سقط\s+في\s+الطبع|ساقطه\s+من\s+الاصل)"
)

S0_XREF_NUM_RE = re.compile(
    r"^(?:قال\s*:?\s*)?(?:انظر(?:\s+ما\s+قبله|\s+الحديث|\s+التعليق)?|راجع|تقدم(?:\s+برقم)?|سبق(?:\s+برقم)?)\s*(?:رقم|برقم)?\s*\(?([0-9]{1,5})\)?"
)
S0_XREF_PREV_RE = re.compile(
    r"^(?:قال\s*:?\s*)?(?:انظر\s+(?:ما\s+سبق|ما\s+قبله|السابق|التعليق\s+السابق|الذي\s+قبله)|"
    r"اسناده\s+(?:كالذي\s+قبله|كسابقه|كاسناد\s+سابقه|مثل\s+الذي\s+قبله)|"
    r"(?:هو\s+)?(?:كما\s+سبق|كما\s+تقدم|كسابقه|كالذي\s+قبله))\b"
)

PURE_EDITORIAL_COMMENT_RE = re.compile(
    r"^(?:تعليقا\s+علي\s+قول\s+(?:المصنف|ابن\s+خزيمه)|"
    r"ساق\s+المصنف\s+اعلي\s+السند|"
    r"ترجم\s+المصنف|"
    r"تنبيه\s*:\s*ترجم\s+المصنف|"
    r"الذي\s+يظهر\s+لي\s+ان\s+المراد|"
    r"وعيسي\s+بن\s+عاصم\s+هو\s+الاسدي|"
    r"انظر\s+سنن\s+البيهقي)"
)

RESCUE_SAHIH_RE = re.compile(
    r"(?:لكن\s+(?:الحديث|المتن|للحديث\s+شواهد|له\s+شاهد|له\s+شواهد)\s*[^\.]{0,55}?(?:صحيح|ثابت|متفق\s+عليه|قوي)|"
    r"(?:و|ف)(?:الحديث|المتن|هو)\s+صحيح(?:\s+(?:لغيره|بشواهده|لشواهده|بطرقه|بما\s+قبله|بما\s+بعده|من\s+طريق|من\s+وجه|بروايه))?|"
    r"صحيح\s+(?:لغيره|بشواهده|لشواهده|بطرقه|بما\s+قبله|بما\s+بعده)|"
    r"نعم\s+هو\s+صحيح\s+لغيره|"
    r"لكن\s+تابعه\s+[^\.]{0,55}(?:وسنده\s+صحيح|علي\s+شرط)|"
    r"له\s+في\s+المسند[^\.]{0,40}اسناد\s+اخر\s+صحيح|"
    r"له\s+شاهد\s+صحيح|"
    r"وقد\s+صرح\s+[^\.]{0,35}بالتحديث[^\.]{0,40}(?:فالسند\s+صحيح|فهو\s+صحيح)|"
    r"الحديث\s+قوي\s+بما\s+قبله|"
    r"اخرجه\s+(?:البخاري|مسلم|الشيخان)\s+(?:من\s+وجه|من\s+طريق)|"
    r"رواه\s+(?:البخاري|مسلم|الشيخان)\s+(?:من\s+وجه|من\s+طريق)|"
    r"هو\s+في\s+الصحيح(?:ين)?|"
    r"له\s+متابع\s+[^\.]{0,45}صحيح|"
    r"قد\s+توبع\s+[^\.]{0,55}(?:فالحديث\s+صحيح|وهو\s+صحيح)|"
    r"خرجته\s+في\s+الصحيحه)"
)
RESCUE_HASAN_RE = re.compile(
    r"(?:لكن\s+(?:الحديث|المتن|له\s+طرق|له\s+شاهد|له\s+شواهد|يقويه|يشهد\s+له|يتقوي)\s*[^\.]{0,65}?(?:حسن|يرقي|يتقوي|صحيح\s+ابي\s+داود|صحيح\s+الجامع|ما\s+قبله|ما\s+بعده|الطريق\s+الاتيه|الحديث\s+الذي\s+قبله)|"
    r"(?:و|ف)(?:الحديث|المتن|هو|السند)\s+حسن(?:\s+(?:لغيره|بشواهده|لشواهده|بما\s+له|بما\s+قبله|بما\s+بعده))?|"
    r"حسن\s+(?:لغيره|بشواهده|لشواهده|بما\s+له|بما\s+قبله|بما\s+بعده)|"
    r"يرقي\s+بمجموعها\s+الي\s+الحسن|"
    r"يتقوي\s+(?:به|بها|بما\s+قبله|بما\s+بعده|بشواهده|بطريق)|"
    r"له\s+شاهد\s+(?:حسن|يتقوي\s+به|في\s+مسند\s+احمد[^\.]{0,30}يتقوي)|"
    r"وله\s+شواهد\s+يتقوي\s+بها|"
    r"فقد\s+صرح\s+[^\.]{0,25}بالتحديث|"
    r"صرح\s+[^\.]{0,25}بالتحديث[^\.]{0,45}(?:فالسند\s+حسن|فهو\s+به\s+حسن)|"
    r"اوردته\s+في\s+صحيح\s+(?:ابي\s+داود|الجامع|الترغيب|النسائي|الترمذي|ابن\s+ماجه))"
)
NEGATED_RESCUE_RE = re.compile(
    r"(?:شاهد\s+قاصر|ولكنه\s+شاهد\s+قاصر|شاهد\s+لكنه\s+ضعيف|شاهد\s+ضعيف|"
    r"لا\s+يتقوي|لم\s+يتقو|لا\s+يصلح\s+للشواهد|لا\s+يرتقي|لا\s+ينفع|"
    r"لا\s+يخلو\s+من\s+ضعف|لكن\s+في\s+الباب\s+حديث\s+اخر\s+صحيح|"
    r"يغني\s+عنه\s+حديث|"
    r"دون\s+قول\s+\S+|دون\s+الفقره)"
)

SEVERE_WEAK_RE = re.compile(
    r"(?:\b(?:موضوع|باطل|كذب|كذاب|كذبوه|متهم\s+بالوضع|متروك|وضاع|لا\s+اصل\s+له|"
    r"ضعيف\s+جدا|واه|واهي|تالف|هالك|شديد\s+الضعف|شبه\s+موضوع|منكر\s+جدا|"
    r"الحديث\s+منكر|والمتن\s+منكر|متنه[^\.]{0,25}منكر|اسناده\s+منكر|خبر\s+منكر|بخبر\s+منكر|منكر\s+الحديث|"
    r"مضطرب|اضطراب\s+شديد|فيه\s+اضطراب|معلول|شاذ|شاذه|مدرج|غير\s+محفوظ|"
    r"لا\s+يصح|لم\s+يصح|لا\s+يثبت|ليس\s+في\s+[^\.]{2,35}شيء\s+صحيح)\b|"
    r"\bساقط\b(?!\s+من\s+الاصل))"
)

MILD_WEAK_RE = re.compile(
    r"(?:\b(?:اسناده\s+ضعيف|سنده\s+ضعيف|حديث\s+ضعيف|ضعيف\s+بهذا\s+الاسناد|ضعيف\s+الاسناد|ضعيف|"
    r"فيه\s+ضعف|فيه\s+لين|لين\s+الحديث|في\s+حفظه\s+لين|سيء\s+الحفظ|سيئ\s+الحفظ|كثير\s+الاوهام|"
    r"ليس\s+بالقوي|ليس\s+بثقه|ضعفه|اعله|علته|فيه\s+عله|"
    r"منقطع|منقطعه|انقطاع|للانقطاع|مرسل|مرسلا|الارسال|بالارسال|معضل|"
    r"مجهول|مستور|لا\s+يعرف|لم\s+اجد\s+له\s+ترجمه|لم\s+يذكر\s+فيه\s+جرحا|"
    r"عنعنه|عنعنته|قد\s+عنعنه|مدلس|لم\s+يصرح\s+بالتحديث|لم\s+يلق|لم\s+يسمع|لم\s+يدرك|"
    r"مختلط|كان\s+اختلط|بعد\s+الاختلاط|"
    r"لولا\s+ان\s+فيه|لولا\s+اختلاط|لولا\s+عنعنه|ان\s+سلم\s+من\s+عنعنه|"
    r"فالصواب\s+وقفه|الصواب\s+وقفه|في\s+الضعيفه|ضعيف\s+ابي\s+داود|ضعيف\s+الجامع|"
    r"وضعفهما\s+اخرون|ضعفهما\s+اخرون)\b)"
)

SAHIH_OPEN_RE = re.compile(
    r"^(?:قال\s*:?\s*)?(?:"
    r"اسناده\s+صحيح|اسناد\s+صحيح|سنده\s+صحيح|الحديث\s+صحيح|حديث\s+صحيح|والحديث\s+صحيح|"
    r"صحيح\s+لغيره|صحيح\s+علي\s+شرط|اسناده\s+علي\s+شرط|علي\s+شرط\s+(?:الشيخين|البخاري|مسلم)|"
    r"اسناده\s+جيد|اسناده\s+قوي|سنده\s+جيد|سنده\s+قوي|"
    r"رجال(?:ه|\s+اسناده)\s+(?:ثقات|كلهم\s+ثقات|رجال\s+الصحيح|رجال\s+الشيخين|رجال\s+مسلم|رجال\s+البخاري)|"
    r"هو\s+عند\s+الشيخين|اخرجه\s+(?:البخاري|مسلم|الشيخان)|رواه\s+(?:البخاري|مسلم|الشيخان)|"
    r"رواه\s+احمد[^\.]{0,30}ورجاله\s+رجال\s+الصحيح|"
    r"التحقيق\s+العلمي\s+يقتضي\s+ان\s+ابن\s+لهيعه\s+صحيح|"
    r"والبيهقي[^\.]{0,25}وقال\s*:?\s*اسناده\s+صحيح|"
    r"محمد\s+بن\s+يزيد\s+الواسطي\s+ثقه|"
    r"صحيح\b)"
)
HASAN_OPEN_RE = re.compile(
    r"^(?:قال\s*:?\s*)?(?:"
    r"اسناده\s+حسن|اسناد\s+حسن|سنده\s+حسن|حديث\s+حسن|الحديث\s+حسن|والحديث\s+حسن|"
    r"حسن\s+لغيره|حسن\s+صحيح|اسناده\s+لا\s+باس\s+به|لا\s+باس\s+باسناده|اسناده\s+صالح|"
    r"حسن\b)"
)

EXTERNAL_AUTH_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ابن حبان", re.compile(r"(?:اخرجه\s+ابن\s+حبان|صححه\s+ابن\s+حبان|في\s+صحيح\s+ابن\s+حبان|وابن\s+حبان)")),
    ("الحاكم", re.compile(r"(?:صححه\s+الحاكم|وقال\s+الحاكم[^\.]{0,35}صحيح|اخرجه\s+الحاكم[^\.]{0,45}(?:وصححه|علي\s+شرط|وقال\s+صحيح))")),
    ("الذهبي", re.compile(r"(?:وافقه\s+الذهبي|وصححه\s+هو\s+والذهبي|وقال\s+الذهبي\s*:?\s*علي\s+شرط)")),
    ("الترمذي", re.compile(r"(?:عند\s+الترمذي[^\.]{0,40}وقال\s*:?\s*حديث\s+(?:حسن|صحيح)|حسنه\s+الترمذي|صححه\s+الترمذي)")),
    ("الهيثمي", re.compile(r"(?:قال\s+الهيثمي[^\.]{0,130}(?:رجاله\s+رجال\s+الصحيح|رجاله\s+ثقات|رجاله\s+موثقون|اسناده\s+حسن|اسناده\s+جيد|محتج\s+بهما|وثقهما\s+قوم))")),
    ("ابن حجر", re.compile(r"(?:صححه\s+(?:الحافظ|ابن\s+حجر)|حسنه\s+(?:الحافظ|ابن\s+حجر))")),
)

EXTERNAL_WEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("الذهبي", re.compile(r"(?:قال\s+الذهبي[^\.]{0,60}(?:منكر|ضعيف|لا\s+يعرف|ليس\s+بالقوي|باطل|موضوع|كذب)|ضعفه\s+الذهبي)")),
    ("ابن حجر", re.compile(r"(?:(?:قال|ذكر)\s+الحافظ[^\.]{0,65}(?:ضعيف|منقطعه|منقطع|شاذه|شاذ|كذبوه|متروك|مجهول)|اعله\s+الحافظ|في\s+التقريب[^\.]{0,55}(?:ضعيف|مجهول|لين|متروك|كثير\s+الاوهام)|العسقلاني)")),
    ("البخاري", re.compile(r"(?:قال\s+(?:عنه\s+)?البخاري[^\.]{0,40}(?:منكر|ضعيف|لا\s+يصح|مرسل)|ضعفه\s+البخاري)")),
    ("أحمد بن حنبل", re.compile(r"(?:عن\s+ابيه\s*:?\s*ليس\s+في|ضعفه\s+احمد|قال\s+احمد[^\.]{0,35}(?:ضعيف|منكر|لا\s+يصح))")),
    ("أبو حاتم", re.compile(r"(?:قال\s+ابو\s+حاتم[^\.]{0,40}(?:ضعيف|لين|منكر|لا\s+يثبت|مرسل)|عن\s+ابيه\s*:?\s*لا\s+يثبت)")),
    ("ابن معين", re.compile(r"(?:قال\s+ابن\s+معين[^\.]{0,40}(?:ليس\s+بثقه|ضعيف|كذبه|كذاب)|ضعفه\s+[^\n]{0,25}ابن\s+معين)")),
    ("الدارقطني", re.compile(r"(?:ضعفه\s+الدارقطني|قال\s+الدارقطني[^\.]{0,40}(?:ضعيف|منكر|مرسل|لا\s+يصح))")),
    ("النسائي", re.compile(r"(?:ضعفه\s+النسائي|قال\s+النسائي[^\.]{0,40}(?:ضعيف|متروك|ليس\s+بثقه|منكر))")),
    ("البيهقي", re.compile(r"(?:اعله\s+البيهقي|ضعفه\s+البيهقي)")),
    ("الشافعي", re.compile(r"(?:قال\s+الشافعي[^\.]{0,45}لم\s+يسمع)")),
    ("أبو زرعة", re.compile(r"(?:ضعفه[^\.]{0,30}ابو\s+زرعه|قال\s+ابو\s+زرعه[^\.]{0,35}(?:فيه\s+لين|ضعيف))")),
    ("مالك", re.compile(r"(?:ضعفه\s+مالك)")),
)


def _norm_verdict(text: str) -> str:
    s = normalize_ar(text)
    for pat, repl in VERDICT_OCR_FIXES:
        s = pat.sub(repl, s)
    return s


def _classify_single_editor_segment(seg_norm: str) -> str:
    if not seg_norm:
        return "empty"
    if S0_XREF_NUM_RE.match(seg_norm) or S0_XREF_PREV_RE.match(seg_norm):
        return "xref"
    if PURE_EDITORIAL_COMMENT_RE.match(seg_norm):
        return "note_only"

    masked = MS_LACUNA_MASK_RE.sub(" نقص_مخطوطه ", seg_norm)

    has_sev = bool(SEVERE_WEAK_RE.search(masked))
    has_mild = bool(MILD_WEAK_RE.search(masked))
    has_neg_rescue = bool(NEGATED_RESCUE_RE.search(masked))
    has_res_s = bool(RESCUE_SAHIH_RE.search(masked)) and not has_neg_rescue
    has_res_h = bool(RESCUE_HASAN_RE.search(masked)) and not has_neg_rescue

    if re.search(r"والحديث\s+صحيح\s+دون\s+الفقره", masked):
        return "rescue_sahih"

    # Explicit 'إسناده ضعيف جدا والحديث باطل' (#362) / 'بل موضوع' / 'الحديث منكر'
    if re.match(
        r"^(?:قال\s*:?\s*)?(?:اسناده\s+ضعيف\s+جدا\s+والحديث\s+باطل|اسناده\s+ضعيف\s+بل\s+موضوع|الحديث\s+منكر|موضوع|باطل)",
        masked,
    ):
        return "severe_weak"

    # Check explicit Matn rescue FIRST when Matn itself is NOT declared fabricated/munkar (rescues #200 & #2247!)
    if has_res_s and not re.search(r"(?:والحديث\s+باطل|والمتن\s+منكر|متنه[^\.]{0,20}منكر|موضوع)", masked):
        return "rescue_sahih"
    if has_res_h and not re.search(r"(?:والحديث\s+باطل|والمتن\s+منكر|متنه[^\.]{0,20}منكر|موضوع)", masked):
        return "rescue_hasan"

    if SAHIH_OPEN_RE.match(masked):
        if has_sev:
            return "severe_weak"
        if re.search(
            r"(?:لولا\s+ان|لولا\s+اختلاط|لولا\s+عنعنه|ان\s+سلم\s+من|غير\s+[^\s]{2,25}\s+(?:فهو\s+لين|فلم\s+اعرفه|لم\s+اجد|لا\s+يعرف|ترجمه\s+ابن\s+ابي\s+حاتم\s+ولم\s+يذكر|فهو\s+متروك)|"
            r"الا\s+ان\s+[^\.]{2,55}(?:لين|ضعيف|منقطع|مرسل|مجهول|مدلس|اختلط)|"
            r"لكنه\s+(?:منقطع|مرسل|معلول|ضعيف)|لكن\s+فيه\s+عله|لكن\s+[^\.]{2,35}مجهول)",
            masked,
        ):
            if re.search(r"(?:وهو\s+صحيح\s+الكتاب|قد\s+توبع|والحديث\s+صحيح|نعم\s+هو\s+صحيح\s+لغيره)", masked):
                return "rescue_sahih"
            return "mild_weak"
        return "sahih"

    if HASAN_OPEN_RE.match(masked):
        if has_sev:
            return "severe_weak"
        if re.search(r"(?:لكنه\s+(?:منقطع|مرسل|ضعيف)|لكن\s+اعله)", masked):
            return "mild_weak"
        return "hasan"

    if has_sev:
        return "severe_weak"
    if has_mild:
        return "mild_weak"

    if re.search(r"(?:^|\s)و?(?:صحيح|متفق\s+عليه|اخرجه\s+البخاري|اخرجه\s+مسلم|رواه\s+مسلم|رواه\s+البخاري|رجاله\s+ثقات|رجاله\s+رجال\s+الصحيح)\b", masked):
        return "sahih"
    if re.search(r"(?:^|\s)و?(?:حسن\s+الحديث|اسناده\s+حسن|حديث\s+حسن|لا\s+باس\s+به|رجاله\s+موثقون|وثقوه)\b", masked):
        return "hasan"

    return "note_only"


def split_s0_editors(s0_text: str) -> tuple[str, str, str]:
    cleaned = clean_raw_markup(s0_text, preserve_newlines=True)
    m = S0_NUM_RE.match(cleaned)
    body = m.group(2).strip() if m else cleaned
    body_fixed = re.sub(r"قال\s+الأعظي\s*:", "قال الأعظمي:", body)

    az_re = re.compile(r"(?:و|ف)?قال\s+الأعظمي\s*:?")
    al_re = re.compile(r"(?:و|ف)?قال\s+الألباني\s*:?")
    m_az = az_re.search(body_fixed)
    m_al = al_re.search(body_fixed)

    if m_az and m_al:
        if m_az.start() < m_al.start():
            az_t = body_fixed[m_az.end() : m_al.start()].strip()
            al_t = body_fixed[m_al.end() :].strip()
        else:
            al_t = body_fixed[m_al.end() : m_az.start()].strip()
            az_t = body_fixed[m_az.end() :].strip()
        pre = body_fixed[: min(m_az.start(), m_al.start())].strip()
        if pre:
            az_t = f"{pre} | {az_t}".strip(" |")
        return az_t, al_t, ""
    if m_az:
        pre = body_fixed[: m_az.start()].strip()
        az_t = body_fixed[m_az.end() :].strip()
        if pre:
            az_t = f"{pre} | {az_t}"
        return az_t, "", ""
    if m_al:
        pre = body_fixed[: m_al.start()].strip()
        al_t = body_fixed[m_al.end() :].strip()
        if pre:
            return "", al_t, pre
        return "", al_t, ""
    return "", "", body_fixed


def classify_ibn_khuzaymah_verdict(
    s0_text: str,
    *,
    bab_has_reservation: bool = False,
    ik_self_weak: bool = False,
    ik_self_doubt: bool = False,
) -> tuple[GradeTier, str, list[str], str, str]:
    ik_unconditional = not (bab_has_reservation or ik_self_weak or ik_self_doubt)

    if not s0_text.strip():
        if ik_self_weak:
            return (
                "daif_consensus",
                "",
                [],
                "ضعّفه ابن خزيمة نفسه (غلطنا / له علة / غير متصل / لم يسمعه)",
                "ibn_khuzaymah_self_weak",
            )
        if bab_has_reservation or ik_self_doubt:
            return (
                "unknown",
                "",
                [],
                "تحفّظ ابن خزيمة (إن صح الخبر / في القلب من إسناده) — يورّث في Stage B",
                "",
            )
        return (
            "sahih",
            "ابن خزيمة (شرط صحيحه)",
            [],
            "صحيح على شرط ابن خزيمة (إدراج بلا تحفّظ ولا تعقّب في المطبوع)",
            "",
        )

    az_raw, al_raw, un_raw = split_s0_editors(s0_text)
    az_norm = _norm_verdict(az_raw)
    al_norm = _norm_verdict(al_raw)
    un_norm = _norm_verdict(un_raw)
    full_norm = _norm_verdict(s0_text)

    az_cls = _classify_single_editor_segment(az_norm)
    al_cls = _classify_single_editor_segment(al_norm)
    un_cls = _classify_single_editor_segment(un_norm)

    active_classes = [c for c in (az_cls, al_cls, un_cls) if c not in ("empty", "note_only", "xref")]
    if not active_classes:
        note = clean_raw_markup(s0_text, preserve_newlines=False)[:220]
        if ik_self_weak:
            return "daif_consensus", "", [], note, "ibn_khuzaymah_self_weak"
        if bab_has_reservation or ik_self_doubt:
            return "unknown", "", [], note, ""
        return "sahih", "ابن خزيمة (شرط صحيحه)", [], f"صحيح على شرط ابن خزيمة | {note}"[:240], ""

    ext_auths: list[str] = []
    for name, pat in EXTERNAL_AUTH_PATTERNS:
        if pat.search(full_norm) and name not in ext_auths:
            ext_auths.append(name)

    ext_weaks: list[str] = []
    for name, pat in EXTERNAL_WEAK_PATTERNS:
        if pat.search(full_norm) and name not in ext_weaks:
            ext_weaks.append(name)

    note_clean = clean_raw_markup(s0_text, preserve_newlines=False)
    m_strip = S0_NUM_RE.match(note_clean)
    note_summary = (m_strip.group(2).strip() if m_strip else note_clean)[:240]

    if "rescue_sahih" in (az_cls, al_cls, un_cls):
        if "severe_weak" not in (az_cls, al_cls, un_cls):
            auths = []
            if al_cls == "rescue_sahih":
                auths.append("الألباني (ت خزيمة)")
            if az_cls == "rescue_sahih":
                auths.append("الأعظمي (ت خزيمة)")
            if not auths:
                auths.append("محقق صحيح ابن خزيمة")
            if ik_unconditional:
                auths.append("ابن خزيمة")
            return "sahih", "، ".join(auths), [], note_summary, ""

    if "rescue_hasan" in (az_cls, al_cls, un_cls):
        if "severe_weak" not in (az_cls, al_cls, un_cls):
            auths = []
            if al_cls == "rescue_hasan":
                auths.append("الألباني (ت خزيمة)")
            if az_cls == "rescue_hasan":
                auths.append("الأعظمي (ت خزيمة)")
            if not auths:
                auths.append("محقق صحيح ابن خزيمة")
            if ik_unconditional:
                auths.append("ابن خزيمة")
            return "hasan", "، ".join(auths), [], note_summary, ""

    pos_set = {"sahih", "hasan", "rescue_sahih", "rescue_hasan"}
    weak_set = {"mild_weak", "severe_weak"}

    has_az_pos = az_cls in pos_set
    has_al_pos = al_cls in pos_set
    has_un_pos = un_cls in pos_set
    has_az_weak = az_cls in weak_set
    has_al_weak = al_cls in weak_set
    has_un_weak = un_cls in weak_set

    if (has_az_pos or has_al_pos or has_un_pos) and not (has_az_weak or has_al_weak or has_un_weak):
        tier: GradeTier = "sahih" if "sahih" in (az_cls, al_cls, un_cls) else "hasan"
        auths = []
        if has_az_pos:
            auths.append("الأعظمي (ت خزيمة)")
        if has_al_pos:
            auths.append("الألباني (ت خزيمة)")
        if has_un_pos and not auths:
            auths.append("محقق صحيح ابن خزيمة")
        if ik_unconditional:
            auths.append("ابن خزيمة")
        return tier, "، ".join(auths), [], note_summary, ""

    if (has_az_pos and has_al_weak) or (has_al_pos and has_az_weak) or (has_un_pos and (has_az_weak or has_al_weak)):
        auths = []
        if ik_unconditional:
            auths.append("ابن خزيمة (صحيحه)")
        if has_az_pos:
            auths.append("الأعظمي (ت خزيمة)")
        if has_al_pos:
            auths.append("الألباني (ت خزيمة)")
        for ea in ext_auths:
            if ea not in auths:
                auths.append(ea)
        weaks = []
        if has_al_weak:
            weaks.append("الألباني (ت خزيمة)")
        if has_az_weak:
            weaks.append("الأعظمي (ت خزيمة)")
        for ew in ext_weaks:
            if ew not in weaks:
                weaks.append(ew)
        return "mukhtalaf", "، ".join(auths), list(dict.fromkeys(weaks))[:3], note_summary, ""

    if has_az_weak and has_al_weak:
        return "daif_consensus", "", [], note_summary, "both_editors_weak:azami_and_albani"

    if "severe_weak" in (az_cls, al_cls, un_cls):
        m_sev = SEVERE_WEAK_RE.search(MS_LACUNA_MASK_RE.sub(" ", full_norm))
        reason = m_sev.group(0).strip() if m_sev else "severe_weak"
        return "daif_consensus", "", [], note_summary, f"severe_weak:{reason}"

    if not ik_unconditional and (has_az_weak or has_al_weak or has_un_weak):
        if ext_auths:
            weaks = []
            if has_al_weak:
                weaks.append("الألباني (ت خزيمة)")
            if has_az_weak:
                weaks.append("الأعظمي (ت خزيمة)")
            weaks.append("ابن خزيمة (تحفّظ)")
            for ew in ext_weaks:
                if ew not in weaks:
                    weaks.append(ew)
            return "mukhtalaf", "، ".join(ext_auths), list(dict.fromkeys(weaks))[:3], note_summary, ""
        return "daif_consensus", "", [], note_summary, "ibn_khuzaymah_doubt_plus_editor_weak"

    auths = ["ابن خزيمة (صحيحه)"]
    for ea in ext_auths:
        if ea not in auths:
            auths.append(ea)
    weaks = []
    if has_al_weak:
        weaks.append("الألباني (ت خزيمة)")
    if has_az_weak:
        weaks.append("الأعظمي (ت خزيمة)")
    if has_un_weak and not weaks:
        weaks.append("الألباني/الأعظمي (ت خزيمة)")
    for ew in ext_weaks:
        if ew not in weaks:
            weaks.append(ew)
    return "mukhtalaf", "، ".join(auths), list(dict.fromkeys(weaks))[:3], note_summary, ""


# ---------------------------------------------------------------------------
# 4. Text Cleaning, Author Remark Separation & Forward Isnad Walker
# ---------------------------------------------------------------------------

def clean_ik_text(text: str) -> str:
    if not text:
        return ""
    s = html.unescape(text)
    s = INLINE_PAGE_MARKER_RE.sub(" ", s)
    s = STAR_MARKER_RE.sub("", s)
    s = clean_raw_markup(s, preserve_newlines=True)
    lines = [re.sub(r"^[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]+", "", ln).strip() for ln in s.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def _map_clean_pos_to_orig(orig: str, target_clean_idx: int, *, include_trailing_diacritics: bool = False) -> int:
    clean_pos = 0
    i = 0
    n = len(orig)
    while i < n and clean_pos < target_clean_idx:
        if not DIACRITICS_RE.match(orig[i]):
            clean_pos += 1
        i += 1
    if include_trailing_diacritics:
        while i < n and DIACRITICS_RE.match(orig[i]):
            i += 1
    return i


def separate_ik_author_commentary(body_text: str) -> tuple[str, str, bool, bool]:
    """Separate Imam Ibn Khuzaymah's trailing 'قال أبو بكر:' commentary from the hadith body.

    1. Strips inline parenthetical '- قال أبو بكر: هو ابن ... -' glosses IN PLACE (fixes #206, #595!).
    2. Protects Abu Bakr al-Siddiq dialogue ('فقال أبو بكر الصديق: يا رسول الله', 'فقال أبو بكر: أنا').
    3. Protects leading 'قال أبو بكر:' mu'allaq/isnad introductions at the start of an entry.
    4. Never splits mid-isnad before a Matn has started!
    """
    if not body_text.strip():
        return "", "", False, False

    # Step 1: Strip short dash-bounded parenthetical glosses inside isnads WITHOUT truncating the Matn!
    cleaned = PARENTHETICAL_ABUBAKR_GLOSS_RE.sub(" ", body_text)
    cleaned = PARENTHETICAL_NARRATOR_GLOSS_RE.sub(" ", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()

    unvoc = strip_diacritics(cleaned).translate(ARABIC_CHAR_MAP)
    split_pos: int | None = None

    for m in QALA_ABU_BAKR_UNVOC_RE.finditer(unvoc):
        start_c = m.start(1)
        tail_u = unvoc[start_c:]

        if start_c < 12:
            continue
        if ABU_BAKR_SIDDIQ_GUARD_RE.match(tail_u):
            continue
        if re.match(r"^(?:و|ف)?قال\s+ابو\s+بكر\s+(?:بن\s+|يعني\s+|في\s+حديثه)", tail_u):
            continue

        before_u = unvoc[:start_c].strip()
        # Guard: if before_u is ONLY a bare isnad fragment (still ends with narrator name and has no Matn
        # quote/verb yet) AND tail_u starts with 'هو ... عن ...', do NOT chop off the Matn!
        if re.match(r"^(?:و|ف)?قال\s+ابو\s+بكر\s*:\s*هو\s+[^\n]{2,45}\s+عن\s+", tail_u):
            continue
        if len(normalize_ar(before_u).split()) < 6:
            continue

        split_pos = start_c
        break

    remark = ""
    main_part = cleaned
    if split_pos is not None:
        cut_orig = _map_clean_pos_to_orig(cleaned, split_pos)
        cand_main = cleaned[:cut_orig].strip()
        cand_rem = cleaned[cut_orig:].strip()
        if len(normalize_ar(cand_main).split()) >= 4:
            main_part = cand_main
            remark = cand_rem

    # Tail self-critique without 'قال أبو بكر:' (strictly anchored on 'ليس ممن يجوز الاحتجاج' to protect #1214 isnad!)
    if not remark:
        m_tail_crit = re.search(
            r"(?:^|[\s\.\»\"])((?:و)?(?:عبيده\s+بن\s+معتب[^\.]{0,25}ليس\s+ممن\s+يجوز|"
            r"هذا\s+الخبر\s+له\s+عله|ولست\s+اعرف|وهذا\s+خطا\s+فاحش|"
            r"في\s+القلب\s+من\s+هذا\s+الاسناد|انا\s+استثنيت\s+صحه\s+هذا\s+الخبر).*)$",
            unvoc,
            re.DOTALL,
        )
        if m_tail_crit and m_tail_crit.start(1) > 40:
            cut_o = _map_clean_pos_to_orig(cleaned, m_tail_crit.start(1))
            if len(normalize_ar(cleaned[:cut_o]).split()) >= 6:
                main_part = cleaned[:cut_o].strip()
                remark = cleaned[cut_o:].strip()

    rem_norm = normalize_ar(remark)
    ik_self_weak = bool(IK_SELF_WEAK_RE.search(rem_norm))
    ik_self_doubt = bool(IK_SELF_DOUBT_RE.search(rem_norm))
    return main_part, remark, ik_self_weak, ik_self_doubt


PROPHET_EPITHET_PREFIX = r"(?<!مولي\s)(?<!مولاه\s)(?<!موالي\s)(?<!زوج\s)(?<!زوجه\s)(?<!خادم\s)(?<!صاحب\s)(?<!اصحاب\s)(?<!عم\s)(?<!عمه\s)(?<!ابنه\s)(?<!بنت\s)(?<!سبط\s)(?<!مؤذن\s)(?<!حواري\s)(?<!شاعر\s)(?<!كاتب\s)(?<!حاضنه\s)"

PROPHET_ANCHOR_IK_RE = re.compile(
    PROPHET_EPITHET_PREFIX
    + r"(?:"
    + r"(?:ان|عن)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
    + r"(?:قال|فقال|سمعت|رايت|سالت|كان|كانت|نهي|امر|صلي|خطب|قضي|بعث|توضا|اغتسل|مسح|قرا|سجد|ركع|دعا|صام|افطر|حج|اعتمر|طاف|رمي|ذبح|نحر|احرم|استلم|لبي|افاض|دخل|خرج|قدم|نزل|اتي|جاء|وقف|مر|جلس|نام|اكل|شرب|سلم|كبر|افتتح|انصرف|استقبل|جمع|قصر|اوتر|قنت|زجر|رخص|فرض|سئل)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
    + r"(?:رسول\s+الله|النبي|نبي\s+الله)\s*[\uFDFA\uFD4C]|"
    + r"(?:رسول\s+الله|النبي)\s+(?:صلي\s+الله\s+عليه\s+وسلم|كان|قال|صلي|نهي|امر|توضا|اغتسل|مسح|قرا|صام|حج|اعتمر|طاف|دخل|خرج|اتي|جاء|مر|بعث|استغفر|سئل)"
    + r")"
)

ISNAD_START_CHECK_RE = re.compile(
    r"^(?:و\s*)?(?:ف\s*)?(?:قد\s+|وقد\s+|وهكذا\s+|كذلك\s+|قال\s*:\s*(?:و\s*)?(?:كذلك\s+|هو\s+ما\s+)?)?"
    r"(?:حدثن[اي]|حدثناه|حدثناهم|حدثتن[اي]|اخبرن[اي]|اخبرناه|اخبرتن[اي]|انبان[اي]|"
    r"ثنا|ثناه|ثني|قنا|نا\b|ناه|انا\b|ارنا|سمعت|قرات\s+علي|روي\s+|رواه\s+|"
    r"(?:بندار|يعقوب|محمد|احمد|يونس|علي|عبد)[^\n،]{0,35}،\s*(?:نا|ثنا|حدثن|اخبرن)|"
    r"بن\s+ابي\s+مليكه،\s*عن\s+|"
    r"عن\s+(?!النبي|رسول\s+الله))"
)

# Forward isnad-link matcher (consumes ONE transmission link + narrator name + optional appositive/co-narrators!)
# Stops immediately before non-isnad verbs/quotes/Prophet anchors/Tahwil 'ح'!
# NOTE: No leading \b inside the negative lookahead so Arabic attached 'و' (e.g. 'وكان', 'وقد', 'وتركناها') NEVER bypasses stop words!
_NARR_TOKEN = r"(?:(?!(?:ح|ايضا|يعني|وهو|وهي|يعرف|كلاهما|جميعا|كلهم|كلهما|سكن|املي|بخبر|حدثن[اي]|حدثناه|حدثناهم|حدثتن[اي]|حدثه|حدثها|حدثهم|حدثته|اخبرن[اي]|اخبرناه|اخبرتن[اي]|اخبره|اخبرها|اخبرهم|اخبرته|انبان[اي]|ثنا|ثناه|ثني|نا|ناه|انا|ارنا|عن|ان|انه|انها|انهم|انهما|قال|قالت|قالا|قالوا|فقال|فقالت|يقول|تقول|سمع|سمعت|سمعا|سمعنا|سمعه|سمعها|راي|رايت|كان|كانت|قد|لم|لا|ما|اذا|لما|ثم|سئل|سئلت|سال|سالت|سالنا|اتي|اتت|اتيت|اتانا|جاء|جاءت|دخل|دخلت|خرج|خرجت|صلي|صلت|شهد|شهدت|توضا|اغتسل|قرا|خطب|بعث|ارسل|حج|اعتمر|صام|طاف|نحر|ذبح|مسح|يرفعه|رفعه|بلغ|روايه|بمثله|مثله|نحوه|بنحوه|بمعناه|بهذا|بذلك|فذكر|وذكر|ذكر|ساق|الا\s+ان|غير\s+ان|ولم\s+يقل|رسول\s+الله|النبي)(?=\s|[،,:؛«\"﴿\-\(\)\.\!\؟]|$))[^\s،,:؛«\"﴿\-\(\)\.\!\؟]+)"

# Matches a narrator name of arbitrary pedigree length (1..18 tokens), NEVER crossing 'ح', commas, or verbs!
_NAME_BODY = (
    rf"(?:{_NARR_TOKEN}(?:\s+{_NARR_TOKEN}){{0,17}})"
    rf"(?:\s*[\uFDFA\uFD4C\uFD41-\uFD45\uFD4D])*"
)

# Leading bare-shaykh opener when initial 'ثنا'/'نا' is elided ('بندار بن بشار، نا معاذ...', 'يعقوب بن إبراهيم الدورقي، حدثنا...')
FWD_ELIDED_LEAD_SHAYKH_RE = re.compile(
    rf"^(?:[\s،,:؛\-\.]*)({_NAME_BODY})(?=\s*،\s*(?:نا\b|ناه\b|ثنا\b|ثناه\b|حدثن|اخبرن|انبان|سمعت|عن\s))"
)

# Link type 1: Standard verb link ('ثنا / نا / حدثنا / أخبرنا / أنبأنا / عن / سمعت / قال: حدثنا / ... <NAME>')
# NOTE: 'انا' (= أخبرنا) is strictly restricted via negative lookahead '(?!\s+و)' and never matched inside narrative clauses!
FWD_LINK_VERB_RE = re.compile(
    r"^(?:[\s،,:؛\-\.]*)"
    r"(?:(?:و|ف)\s*)?"
    r"(?:(?:قد|كذلك|وهكذا|ايضا|قال\s*:?\s*(?:و\s*)?(?:كذلك|هو\s+ما)?|قالت\s*:?|قالا\s*:?|قالوا\s*:?|ف?قال\s+[^\s،:]{2,22}\s*:?)\s+)?"
    r"(?:(?:و|ف)\s*)?"
    r"(?:حفظته\s+(?:من|عن)|كتب\s+الي|قرات(?:ه)?\s+علي|"
    r"حدثن[اي](?:\s+به|\s+بذلك|\s+بمثل\s+حديث\s+\S+)?|حدثناه|حدثناهم|حدثتن[اي]|حدث(?=\s)|"
    r"اخبرن[اي](?:\s+به|\s+بذلك)?|اخبرناه|اخبرتن[اي]|"
    r"انبان[اي]|ثنا(?:\s+به|\s+بذلك|\s+ايضا)?|ثناه|ثني|قنا|نا(?:\s+به|\s+بذلك|\s+بخبر|\s+ايضا)?|ناه|ارنا|"
    r"سمعت(?:\s+من)?|سمعنا(?:\s+من)?|سمعا(?:\s+من)?|سمع(?:\s+من)?|"
    r"روي(?:\s+هذا\s+الخبر)?|رواه|وذكر|"
    r"عن(?!\s+(?:النبي|رسول\s+الله|نبي\s+الله)\b))(?:[\s،,:]+)"
    r"(?:يعني\s+)?"
    rf"({_NAME_BODY})"
)

# Restricted 'انا' (= أخبرنا) link ONLY when starting the isnad or right after a comma/colon/verb before a narrator name (NEVER 'جئت أنا والفضل' / 'كنت أنا ورسول الله'!)
# NOTE: 'علي(?!\s+بن\b)' protects narrator 'علي بن صالح / علي بن خشرم / علي بن حجر' (#887, #1636, #1788)!
FWD_LINK_ANA_ABBREV_RE = re.compile(
    r"^(?:[\s،,:؛\-\.]*)(?:(?:و\s*)?قال\s+[^\s،:«\"]{2,20}\s*:\s*|قال[او]?\s*:?\s*)?انا\s+"
    r"(?!(?:و(?:رسول|النبي|ابي|اخي|امي|امراتي|زوجتي|الفضل|يتيم|نحن|هو|هي|هم|انت|انتم|ابن\s+عم|غلام|حنظله|علقمه|ابو\s+بكر\s+الصديق)|"
    r"من|في|علي(?!\s+بن\b)|الي|بالمدينه|بمكه|اقرب|اولي|اخوف|اعلم|احق|خير|نبي|رسول|الله|وهو|وهي|وهم|انت|انتم)(?=\s|[،,:؛«\"﴿\-\.]|$))"
    rf"({_NAME_BODY})"
    r"(?=\s*(?:،|\-|بن\s|قال|عن\s|نا(?=\s|$)|ثنا|حدثن|اخبرن|يعني|وهو|وهي|ح(?=\s|$)))"
)

# Link type 2: 'أن <NAME> حدثه / أخبره / سمع ...' (ONLY consumes 'أن' when followed by an isnad transmission verb!)
FWD_LINK_ANNA_RE = re.compile(
    r"^(?:[\s،,:؛\-\.]*)"
    r"(?:و\s*)?ان\s+"
    rf"({_NAME_BODY})"
    r"\s*(?:،\s*)?"
    r"(?=(?:حدثه|حدثها|حدثهم|حدثني|حدثنا|حدثته|اخبره|اخبرها|اخبرهم|اخبرني|اخبرنا|اخبرته|"
    r"سمع\s+(?!رسول|النبي)|سمعت\s+(?!رسول|النبي)|قال\s*:?\s*(?:حدثن|اخبرن|ثنا|نا|سمعت)))"
)

# Inline dash-enclosed editorial/gloss parenthetical inside an isnad ('- وهذا لفظ حديث بندار -', '- يعني ابن جعفر -', '- بخبر غريب غريب -')
FWD_DASH_PAREN_RE = re.compile(
    r"^(?:[\s،,:؛\.]*)[-–—]\s*[^-–—«\"﴿\n]{1,125}[-–—]"
)

# Link type 3: Passive/trailing transmission glue & narrator appositives right after a narrator name
# NOTE: Longest suffix first ('حدثهم|حدثها|حدثته|حدثه', 'اخبرهم|اخبرها|اخبرته|اخبره') so 'حدثهم' NEVER leaves dangling 'م'!
FWD_POST_NAME_GLUE_RE = re.compile(
    r"^(?:[\s،,:؛\-\.]*)"
    r"(?:"
    r"حدثهم|حدثها|حدثته|حدثه|اخبرهم|اخبرها|اخبرته|اخبره|"
    r"يحدث(?!\s+عن\s+(?:النبي|رسول\s+الله))|تحدث|"
    r"سمعه(?:\s+من)?|سمعها|وسمعته\s+من\s+[^\s،:]+|"
    r"ثم\s+لقيت\s+[^\s،:]+(?:\s+[^\s،:]+){0,2}\s*[،,]?\s*فحدثني|"
    r"فاخبرني\s+ان\s+اباه\s+اخبرهم\s*(?:قال\s*:?)?|"
    r"حدثني\s+ان\s+اباه\s+[^\s،:]{2,20}\s+حدثه|"
    r"وكان\s+(?:من\s+اعلم\s+الانصار|قد\s+ادرك\s+نفرا\s+من\s+اصحاب\s+النبي\s*[\uFDFA\uFD4C]?)|"
    r"ثم\s+ال[^\s،:]+[^،:«\"﴿\n]{0,35}(?=\s*،\s*عن\s)|"
    r"السنه(?=\s+قال\s*:?\s*(?:حدثن|اخبرن|ثنا|نا(?=\s|$)))|"
    r"وهذا[،,]?\s+(?:لفظ\s+)?حديث\s+[^\s،:]+(?:\s+[^\s،:]+){0,2}(?:،\s*وهو\s+احسنهم\s+سياقا\s+للحديث)?(?=\s*[،,:]?\s*(?:حدثن|اخبرن|ثنا|نا(?=\s|$)|عن\s))|"
    r"مره(?=\s+قال\s*:?\s*(?:حدثن|اخبرن|ثنا|نا(?=\s|$)))|"
    r"ايضا(?:\s+نحوه)?(?=\s*[،,:]?\s*(?:قال|و?ثنا|و?نا(?=\s|$)|و?حدثن|و?اخبرن|عن\s))|"
    r"غير\s+مفسر(?=\s+و?(?:حدثن|اخبرن|ثنا|نا(?=\s|$)))|"
    r"وغيرهم(?=\s+قال[او]?\b)|"
    r"يعني\s+(?:ابن\s+)?[^\s،,:؛«\"﴿\-]+(?:\s+(?!ح(?=\s|$)|حدثن|اخبرن|ثنا|نا(?=\s|$)|عن(?=\s|$)|قال)[^\s،,:؛«\"﴿\-]+){0,6}|"
    r"يعرف\s+ب[^\s،,:؛«\"﴿\-]+(?:\s+(?!ح(?=\s|$)|حدثن|اخبرن|ثنا|نا(?=\s|$)|عن(?=\s|$)|قال)[^\s،,:؛«\"﴿\-]+){0,4}|"
    r"و(?:هو|هي)\s+[^\s،,:؛«\"﴿\-]+(?:\s+(?!ح(?=\s|$)|حدثن|اخبرن|ثنا|نا(?=\s|$)|عن(?=\s|$)|قال)[^\s،,:؛«\"﴿\-]+){0,12}|"
    r"(?:سكن|املي|وكتبته|كتبته|بخبر\s+غريب|ان\s+كان\s+حفظ\s+اتصال\s+الاسناد|يقال\s+له|مؤذن\s+مسجد|مولي\s+[^\s،:]+|يتيم\s+[^\s،:]+|كاتب\s+[^\s،:]+|زوج\s+النبي|خادم\s+رسول\s+الله|صاحب\s+رسول\s+الله|ام\s+المومنين|رجل\s+من\s+بني|من\s+اهل|من\s+كبار)[^،:؛«\"﴿\-\n]{0,55}(?=\s*[،,:\-]?\s*(?:قال|قالت|قالا|قالوا|و?حدثن|و?اخبرن|و?انبان|و?ثنا|و?نا(?=\s|$)|انا(?=\s)|عن\s|ح(?=\s|$)))|"
    r"قال[او]?\s*:?\s*(?=و?(?:حدثن|حدثناه|اخبرن|انبان|ثنا|ثناه|نا(?=\s|$)|ناه|انا(?=\s)|سمعت|سمع\s|حفظته|قرات\s+علي|عن\s+(?!النبي|رسول)))|"
    r"يقول\s*:?\s*(?=و?(?:حدثن|اخبرن|ثنا|نا(?=\s|$)|سمعت|اخبرني|حدثني))|"
    r"انه\s+(?=سمع\s+(?!رسول|النبي)|اخبره|حدثه)|انها\s+(?=سمعت\s+(?!رسول|النبي)|اخبرته|حدثته)|"
    r"اخبره\s+انه\s+(?=سمع\s+(?!رسول|النبي)|اخبره|حدثه)|"
    r"(?:كلهم|كلاهما|كلهما|جميعا)(?=\s*[،,:\-]?\s*(?:عن\s|ح(?=\s|$)|و?حدثن|و?اخبرن|و?ثنا|و?نا(?=\s|$)|قال))"
    r")"
)

# Co-narrator extension: '، و<NAME>' (Arabic 'و' is attached directly with NO space!)
FWD_CONARR_RE = re.compile(
    r"^(?:[\s،,:؛]*)"
    r"و\s*"
    r"(?!(?:حدثن|حدثه|اخبرن|اخبره|انبان|ثنا|ثناه|ثني|نا(?=\s|$)|ناه|انا(?=\s|$)|عن(?=\s|$)|سمعت|سمع(?=\s|$)|ذكر|ساق|زاد|قال|قالت|قالا|قالوا|كان|كانت|قد(?=\s|$)|لم(?=\s|$)|لا(?=\s|$)|ما(?=\s|$)|اذا|لما|ثم(?=\s|$)|ليس|غير|الا(?=\s|$)|ان(?=\s|$)|انه|انها|ترك|نحن|ذلك|هذا|هذه|هو(?=\s|$)|هي(?=\s|$)|ح(?=\s|$)))"
    rf"({_NAME_BODY})"
    r"(?=\s*(?:،|\-|قالا|قالوا|قال\s*:?\s*[^\s،:]+|جميعا|كلاهما|كلهما|كلهم|يعني|وهو|وهي|يعرف|سكن|املي|عن\s|حدثن|اخبرن|انبان|ثنا|نا(?=\s|$)|سمعت|ح(?=\s|$)))"
)

# Tahwil inside the isnad walk: 'ح، وحدثنا...' / '، ح وثنا...'
FWD_TAHWIL_RE = re.compile(
    r"^(?:[\s،,:؛\-\.]*)(?:\(\s*ح\s*\)|ح)(?=[\s،,:؛\-]+(?:و\s*)?(?:حدثن|حدثناه|اخبرن|انبان|ثنا|ثناه|نا(?=\s|$)|ناه|انا(?=\s)|قال|عن\s))"
)

# Parallel chain right after 'عن رسول الله ﷺ', 'قال: قال رسول الله ﷺ:', 'قال: قال ابن جريج:', or 'أنهما سمعا ذلك من أبي محذورة' (#29, #66, #361, #385, #418, #814)
FWD_PARALLEL_NO_HA_RE = re.compile(
    r"^(?:[\s،,:؛\.]*)"
    r"(?:"
    r"(?:قال\s*:?\s*)?(?:(?:انه\s+سال\s+[^\n:]{2,35}\s+ف?قال\s*:?\s*)?(?:قال|عن)\s+(?:رسول\s+الله|النبي)\s*[\uFDFA\uFD4C]?\s*(?:قال\s*)?[،,:]*\s*)|"
    r"(?:قال\s*:?\s*قال\s+[^\s،:]{2,22}(?:\s+بن\s+[^\s،:]{2,20})?\s*:\s*)|"
    r"(?:انهما\s+سمعا\s+ذلك[^،:]{0,30}[،,]\s*)"
    r")"
    r"(?=(?:ح[\s،,]+)?(?:و\s*)?(?:حدثن[اي]|حدثناه|اخبرن[اي]|انبان[اي]|ثنا|ثناه|نا(?=\s|$)|ناه))"
)

# Co-shaykh verb splits: 'قال بندار: حدثنا، وقال أبو موسى: حدثني ...', 'قال زياد: قال: ثنا ...، وقال الآخران، عن ...', 'قال زياد، وأحمد قال: أخبرنا ...'
# STRICTLY forbids opening quotes «/" in shaykh name AND requires explicit space/comma/colon before the verb (NEVER splits 'نهانا'/'خرجنا'/'كنا'!)
FWD_QALA_SHAYKH_ISNAD_RE = re.compile(
    r"^(?:[\s،,:؛\-\.]*)(?:و\s*)?(?:قال\s*:\s*)?قال(?:ت|ا|وا)?\s*:?\s*(?:لي\s+)?"
    r"(?:[^\s،,:؛\-«\"﴿]{2,22}(?:\s+(?:بن\s+|ابي\s+|وهو\s+ابن\s+)?[^\s،,:؛\-«\"﴿]{2,20}){0,3})"
    r"(?:\s*،\s*و[^\s،,:؛\-«\"﴿]{2,22})?"
    r"(?:\s+في\s+(?:حديثه|هذه\s+القصه))?"
    r"(?:\s*[،,:]*\s+قال\s*:?)?"
    r"(?:[\s،,:]+)"
    r"(?:"
    r"(?:و\s*)?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|ثنا|ثني|نا(?=\s|$)|سمعت)\s*[،,:\-]*\s*(?=(?:و\s*)?قال\b)|"
    r"(?:قال\s+[^\s،:«\"]{2,22}\s*:\s*)(?=(?:و\s*)?قال\b)|"
    r"(?=(?:و\s*)?(?:حدثن[اي]|حدثناه|اخبرن[اي]|انبان[اي]|ثنا|ثناه|نا(?=\s|$)|ناه|سمعت|عن\s+(?!النبي|رسول)))"
    r")"
)

# Bare Prophet-formula-only remainder (no actual Matn words, e.g. #812 'أن رسول الله ﷺ قال', #1962 'رسول الله ﷺ،', #1977 'قال: قال رسول الله ﷺ')
BARE_PROPHET_STUB_RE = re.compile(
    r"^(?:(?:قال(?:ت)?|يقول|تقول)\s*){0,2}(?:ان\s+|عن\s+)?(?:رسول\s+الله|النبي|نبي\s+الله)(?:\s+صلي\s+الله\s+عليه\s+وسلم)?(?:\s+(?:قال(?:ت)?|يقول))?$"
)

# Secondary-chain lead-in right at start of Matn ('قال: قال جرير بن عبد الله: كنا...', 'قال: أخبرني أنس...')
MATN_SECOND_SPEAKER_RE = re.compile(
    r"^(?:قال\s*:?\s*)?(?:قال|قالت)\s+([^\n،:؛«\"﴿]{2,35}?)\s*:\s*"
)

FAMILY_REF_RE = re.compile(r"^(?:ابيه|جده|امه|عمه|اخيه|خاله|خالته|عمته|امراته|زوجته|جدته)$")

NON_SPEAKER_RE = re.compile(
    r"^(?:النبي|رسول الله|نبي الله|الله|ربه|حديث|خبر|قوله|باب|شيء|الناس|"
    r"الصلاه|الصوم|الصيام|الوضوء|الزكاه|الحج|العمره|الجمعه|الوتر|الاذان|"
    r"الماء|المطر|الشمس|القمر|الليل|النهار|رجل|امراه|قوم|اهل|"
    r"ان|لا|ما|من|في|علي|الي|هو|هي|هم|هذا|هذه|ذلك|تلك)$"
)
ISNAD_JUNK_IN_SPEAKER_RE = re.compile(
    r"\b(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|ثنا|نا\b|قال حدثنا|قال اخبرنا|قال ثنا|قال نا|سمعت|يقول|يحدث)\b"
)

KNOWN_SAHABAH_RE = re.compile(
    r"(?:ابي\s+هريره|ابو\s+هريره|ابن\s+عمر|عبد\s+الله\s+بن\s+عمر|ابن\s+عباس|عبد\s+الله\s+بن\s+عباس|"
    r"ابن\s+مسعود|عبد\s+الله\s+بن\s+مسعود|ابن\s+عمرو|عبد\s+الله\s+بن\s+عمرو|عائشه|ام\s+سلمه|ام\s+حبيبه|ام\s+عطيه|ام\s+هانئ|ام\s+الفضل|ام\s+سليم|ام\s+معقل|ام\s+قيس|ميمونه|حفصه|زينب|اسماء|فاطمه|صفيه|سوده|جويريه|"
    r"انس(?:\s+بن\s+مالك)?|جابر(?:\s+بن\s+عبد\s+الله|\s+بن\s+سمره)?|ابي\s+سعيد|ابو\s+سعيد|"
    r"ابي\s+موسي|ابو\s+موسي|ابي\s+ذر|ابو\s+ذر|ابي\s+الدرداء|ابو\s+الدرداء|ابي\s+ايوب|ابو\s+ايوب|"
    r"ابي\s+قتاده|ابو\s+قتاده|ابي\s+بكره|ابو\s+بكره|ابي\s+بكر|ابو\s+بكر|عمر(?:\s+بن\s+الخطاب)?|"
    r"عثمان(?:\s+بن\s+عفان)?|علي(?:\s+بن\s+ابي\s+طالب)?|سعد(?:\s+بن\s+ابي\s+وقاص|\s+بن\s+عباده)?|"
    r"سهل\s+بن\s+سعد|سعيد\s+بن\s+زيد|طلحه|الزبير|عبد\s+الرحمن\s+بن\s+عوف|معاذ\s+بن\s+جبل|"
    r"حذيفه|زيد\s+بن\s+ثابت|زيد\s+بن\s+ارقم|زيد\s+بن\s+خالد|البراء(?:\s+بن\s+عازب)?|"
    r"ابي\s+امامه|ابو\s+امامه|عقبه\s+بن\s+عامر|معاويه|عمران\s+بن\s+حصين|سمره\s+بن\s+جندب|"
    r"عباده\s+بن\s+الصامت|شداد\s+بن\s+اوس|ابو\s+مسعود|ابي\s+مسعود|ابن\s+الزبير|عبد\s+الله\s+بن\s+الزبير|"
    r"المغيره\s+بن\s+شعبه|جرير\s+بن\s+عبد\s+الله|سلمان|بلال|عمار|خباب|صعصعه|مالك\s+بن\s+الحويرث|"
    r"وائل\s+بن\s+حجر|ثوبان|سفينه|رافع\s+بن\s+خديج|المسور|النعمان\s+بن\s+بشير|ابو\s+طلحه|ابي\s+طلحه|"
    r"ابي\s+رافع|ابو\s+رافع|ابي\s+محذوره|ابو\s+محذوره|ابي\s+شريح|ابو\s+شريح|ابي\s+برزه|ابو\s+برزه|"
    r"ابي\s+واقد|ابو\s+واقد|كعب\s+بن\s+عجره|كعب\s+بن\s+مالك|عوف\s+بن\s+مالك|سلمه\s+بن\s+الاكوع|"
    r"ابو\s+حميد|ابي\s+حميد|عبد\s+الله\s+بن\s+زيد|عبد\s+الله\s+بن\s+ابي\s+اوفي|عبد\s+الله\s+بن\s+مغفل|"
    r"عبد\s+الله\s+بن\s+جعفر|عبد\s+الله\s+بن\s+سلام|عبد\s+الله\s+بن\s+بسر|الحسن\s+بن\s+علي|الحسين\s+بن\s+علي|"
    r"ابي\s+بن\s+كعب|اسامه\s+بن\s+زيد|الفضل\s+بن\s+عباس|خالد\s+بن\s+الوليد|عمرو\s+بن\s+العاص|"
    r"المقداد|بريده|حكيم\s+بن\s+حزام|ضباعه|الشفاء|بسره|عياض|جبير\s+بن\s+مطعم|محمود\s+بن\s+الربيع|"
    r"عمير|قيس|سبيعه|فاطمه\s+بنت\s+قيس|عائذ|خزيمه|يعلي\s+بن\s+اميه|صفوان\s+بن\s+اميه|عروه\s+البارقي|"
    r"واثله|عدي\s+بن\s+حاتم|عمرو\s+بن\s+حزم|معقل\s+بن\s+يسار|طليق|طارق|عصمه|ابو\s+جهيم|ابي\s+جهيم|"
    r"عمرو\s+بن\s+عنبسه|المهاجر\s+بن\s+قنفذ|وابصه\s+بن\s+معبد|قيس\s+بن\s+عاصم|عبد\s+الله\s+بن\s+مسعود)"
)

KNOWN_TABIIN_RE = re.compile(
    r"^(?:محمد\s+بن\s+يحيي|الزهري|ابن\s+شهاب|سعيد\s+بن\s+المسيب|سعيد\s+بن\s+جبير|عروه\s+بن\s+الزبير|"
    r"القاسم\s+بن\s+محمد|سالم\s+بن\s+عبد\s+الله|نافع|عكرمه|مجاهد|عطاء|طاوس|الشعبي|ابراهيم(?:\s+النخعي)?|"
    r"الحسن(?:\s+البصري)?|قتاده|ابن\s+سيرين|مسروق|علقمه|الاسود|شريح|مكحول|عمر\s+بن\s+عبد\s+العزيز|"
    r"مالك|الاوزاعي|الشافعي|سفيان|شعبه|وكيع|حماد|معمر|ابن\s+جريج|الاعمش|ابو\s+اسحاق|"
    r"ابو\s+سلمه|ابو\s+صالح|ابو\s+الزبير|ابو\s+قلابه|ابو\s+العاليه|عبيد\s+الله\s+بن\s+عبد\s+الله|"
    r"يحيي\s+بن\s+سعيد|يحيي\s+بن\s+ابي\s+كثير|عمرو\s+بن\s+دينار|حبيب\s+بن\s+ابي\s+ثابت|"
    r"عاصم\s+الاحول|ابو\s+حازم|مروان\s+الاصفر|عبد\s+الرحمن\s+بن\s+يزيد|ابن\s+المبارك|"
    r"ابو\s+بكر\s+بن\s+خزيمه|محمد\s+بن\s+اسحاق|سعيد\s+المقبري|ابو\s+عامر|يزيد\s+بن\s+شيبان)\b"
)

QUDSI_UNVOC_RE = re.compile(
    r"(?:يرويه\s+عن\s+ربه|فيما\s+يروي\s+عن\s+(?:الله|ربه)|فيما\s+يرويه\s+عن\s+(?:الله|ربه)|"
    r"(?<!كما\s)(?<!اليس\sقد\s)(?<!الذي\s)(?:قال|يقول)\s+الله\s+"
    r"(?:تعالي|عز\s+وجل|تبارك\s+وتعالي|سبحانه\s+وتعالي|جل\s+وعلا|تبارك\s+اسمه)"
    r"(?!\s*(?:فيه\s*)?[\-–—:،«\"\s]*(?:﴿|__QURAN__))|"
    r"(?<!كما\s)(?<!اليس\sقد\s)(?:قال|يقول)\s+الله\s*:(?!\s*(?:﴿|__QURAN__|اكبر|ورسوله))|"
    r"(?<!ماذا\s)(?:قال|يقول)\s+ربكم\b(?!\s*[؟\?])|"
    r"(?<!كما\s)قال\s+تبارك\s+وتعالي(?!\s*(?:فيه\s*)?[\-–—:،«\"\s]*(?:﴿|__QURAN__)))"
)
QURAN_BLOCK_RE = re.compile(r"﴿[^﴾]*﴾")


def _clean_speaker(raw_name: str) -> str:
    s = clean_raw_markup(raw_name, preserve_newlines=False)
    s = re.sub(r"^[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]+", "", s)
    s = LIGATURE_RE.sub("", s)
    s = re.sub(r"\s*رض[يى]\s+الله\s+عن(?:ه|ها|هما|هم|هن)\s*", "", s)
    s = re.sub(r"\s*[-–—]\s*(?:يعني|وهو|وهي|قال|رجل)[^-–—]*$", "", s)
    s = re.sub(r"\s+(?:يعني|وهو|وهي|يقال\s+له|سكن\s+بغداد|بخبر\s+غريب|أملى\s+من\s+أصله|رجل\s+من\s+بني)\s+.*$", "", s)
    s = re.sub(r"\s+(?:مولى|زوج|خادم|صاحب)\s+(?:رسول\s+الله|النبي).*$", "", s)
    s = re.sub(r"^(?:و|ف)?(?:عن|أن|ان|أخبرني|أخبرنا|حدثني|حدثنا|سمعت|سمع)\s+", "", s)
    s = re.sub(r"\s+", " ", s).strip(" ،,:؛.-ـ«»\"'()[]")
    n = normalize_ar(s)
    if not n or len(n) < 2 or len(n) > 55:
        return ""
    if NON_SPEAKER_RE.match(n) or ISNAD_JUNK_IN_SPEAKER_RE.search(n):
        return ""
    if re.search(r"\b(?:النبي|رسول\s+الله|صلي\s+الله)\b", n):
        return ""
    return s


def _resolve_family_speaker(speaker: str, prev_speakers: list[str]) -> str:
    sn = normalize_ar(speaker)
    if not FAMILY_REF_RE.match(sn):
        return speaker
    if prev_speakers:
        prev = prev_speakers[-1]
        pn = normalize_ar(prev)
        m_ibn = re.search(r"([^\s،:]+)\s+بن\s+([^\s،:]+(?:\s+بن\s+[^\s،:]+)?)$", pn)
        if m_ibn:
            if sn == "ابيه":
                return f"{m_ibn.group(2)} (والد {m_ibn.group(1)})"
            if sn == "جده":
                parts = m_ibn.group(2).split(" بن ")
                if len(parts) >= 2:
                    return f"{parts[1]} (جد {m_ibn.group(1)})"
                return f"جد {m_ibn.group(1)} بن {m_ibn.group(2)}"
        if pn and not FAMILY_REF_RE.match(pn):
            return f"{speaker} ({prev})"
    return speaker


TRAILING_SECONDARY_CHAIN_UNVOC_RE = re.compile(
    r"(?:[\»\"\.])\s*(?:ح\s+)?(?:و\s*)?(?:نا|ناه|ثنا|ثناه|حدثنا|حدثني|اخبرنا|اخبرني)\s+[^\n«\"]{10,450}$"
)


def _strip_trailing_lafz_note(matn: str) -> str:
    m = TRAILING_LAFZ_NOTE_RE.search(matn)
    if m:
        cand = matn[: m.start()].strip()
        if len(normalize_ar(cand).split()) >= 5:
            matn = cand
    # Strip trailing secondary isnad stub appended after closing quote without a new hadith number (#514)
    unvoc = strip_diacritics(matn).translate(ARABIC_CHAR_MAP)
    m2 = TRAILING_SECONDARY_CHAIN_UNVOC_RE.search(unvoc)
    if m2:
        cut_o = _map_clean_pos_to_orig(matn, m2.start() + 1, include_trailing_diacritics=True)
        cand2 = matn[:cut_o].strip()
        if len(normalize_ar(cand2).split()) >= 5:
            matn = cand2
    return matn


def _walk_isnad_chain(raw: str, unvoc: str) -> tuple[str, int, bool]:
    """Deterministically walk forward link-by-link through a classical isnad chain.

    Returns: (last_clean_speaker, cut_pos_in_unvoc, is_bare_chain_only)
    """
    pos = 0
    n = len(unvoc)
    speakers: list[str] = []
    steps = 0

    # Handle elided first verb ('بندار بن بشار، نا معاذ...', 'يعقوب بن إبراهيم الدورقي، حدثنا...')
    m_lead = FWD_ELIDED_LEAD_SHAYKH_RE.match(unvoc)
    if m_lead:
        raw_sp = raw[_map_clean_pos_to_orig(raw, m_lead.start(1)) : _map_clean_pos_to_orig(raw, m_lead.end(1), include_trailing_diacritics=True)]
        cs = _clean_speaker(raw_sp)
        if cs:
            speakers.append(cs)
        pos = m_lead.end()

    while pos < n and steps < 150:
        steps += 1
        sub = unvoc[pos:]

        # Check Tahwil 'ح'
        m_t = FWD_TAHWIL_RE.match(sub)
        if m_t:
            pos += m_t.end()
            continue

        # Check parallel chain right after 'عن رسول الله ﷺ' / 'قال رسول الله ﷺ:' without 'ح' (#29, #66, #361, #385, #418, #814)
        m_pnh = FWD_PARALLEL_NO_HA_RE.match(sub)
        if m_pnh and speakers:
            pos += m_pnh.end()
            continue

        # Check dash-enclosed editorial/gloss parenthetical inside isnad ('- وهذا لفظ حديث بندار -', '- يعني ... -')
        m_dp = FWD_DASH_PAREN_RE.match(sub)
        if m_dp and speakers:
            pos += m_dp.end()
            continue

        # Check 'قال <shaykh>:' followed by isnad verb or co-shaykh split
        m_qs = FWD_QALA_SHAYKH_ISNAD_RE.match(sub)
        if m_qs:
            pos += m_qs.end()
            continue

        # Check post-name glue ('حدثه', 'أخبره', 'يحدث', 'قالا: حدثنا', 'يعني ...', 'وهو ...', etc.)
        m_g = FWD_POST_NAME_GLUE_RE.match(sub)
        if m_g and speakers:
            pos += m_g.end()
            continue

        # Check co-narrator ('، و<NAME>' followed by 'قالا/قالوا/عن/حدثنا')
        m_cn = FWD_CONARR_RE.match(sub)
        if m_cn and speakers:
            s1 = pos + m_cn.start(1)
            e1 = pos + m_cn.end(1)
            raw_sp = raw[_map_clean_pos_to_orig(raw, s1) : _map_clean_pos_to_orig(raw, e1, include_trailing_diacritics=True)]
            cs = _clean_speaker(raw_sp)
            if cs:
                speakers.append(cs)
            pos += m_cn.end()
            continue

        # Check primary isnad verb link
        m_v = FWD_LINK_VERB_RE.match(sub)
        if m_v:
            s1 = pos + m_v.start(1)
            e1 = pos + m_v.end(1)
            raw_sp = raw[_map_clean_pos_to_orig(raw, s1) : _map_clean_pos_to_orig(raw, e1, include_trailing_diacritics=True)]
            cs = _clean_speaker(raw_sp)
            if cs:
                speakers.append(cs)
            pos += m_v.end()
            continue

        # Check restricted 'أنا' (= أخبرنا) ONLY at chain start or right after comma/colon/verb (NEVER inside Matn!)
        m_ana = FWD_LINK_ANA_ABBREV_RE.match(sub)
        if m_ana and (
            pos == 0
            or sub.lstrip().startswith(("،", ":", "قال", "وقال"))
            or unvoc[max(0, pos - 3) : pos].strip().endswith(("،", ":"))
        ):
            s1 = pos + m_ana.start(1)
            e1 = pos + m_ana.end(1)
            raw_sp = raw[_map_clean_pos_to_orig(raw, s1) : _map_clean_pos_to_orig(raw, e1, include_trailing_diacritics=True)]
            cs = _clean_speaker(raw_sp)
            if cs:
                speakers.append(cs)
            pos += m_ana.end()
            continue

        # Check 'أن <NAME>' ONLY when followed by an isnad transmission verb ('حدثه/أخبره/سمع')
        m_a = FWD_LINK_ANNA_RE.match(sub)
        if m_a:
            s1 = pos + m_a.start(1)
            e1 = pos + m_a.end(1)
            raw_sp = raw[_map_clean_pos_to_orig(raw, s1) : _map_clean_pos_to_orig(raw, e1, include_trailing_diacritics=True)]
            cs = _clean_speaker(raw_sp)
            if cs:
                speakers.append(cs)
            pos += m_a.end()
            continue

        break

    # Skip trailing punctuation/conjunctions right at the isnad-to-matn boundary
    while pos < n and unvoc[pos] in " ،,:؛.-ـ":
        pos += 1

    # Check if the chain ended with NO Matn at all (bare secondary chain or bare 'قال رسول الله ﷺ' stub!)
    rem_norm = normalize_ar(unvoc[pos:])
    rem_words = rem_norm.split()
    is_bare = len(speakers) >= 1 and (len(rem_words) < 2 or bool(BARE_PROPHET_STUB_RE.match(rem_norm)))

    if not speakers:
        return "", 0, False

    last_sp = _resolve_family_speaker(speakers[-1], speakers[:-1])
    return last_sp, pos, is_bare


def extract_ik_speaker_and_matn(
    body_text: str,
    *,
    inherited_sahabi: str = "",
) -> tuple[str, str, bool, bool]:
    """Extract (sahabi_name, matn_original, is_muallaq, is_bare_chain) from a Sahih Ibn Khuzaymah body."""
    raw = body_text.strip()
    if not raw:
        return inherited_sahabi, "", False, True

    # Strip leading 'قال أبو بكر:' wrapper when introducing a mu'allaq or secondary isnad (#441, #883, #1038, #1195, #1418, #1935, #2264, #2317, #2328, #2840...)
    had_abubakr_lead = False
    unvoc0 = strip_diacritics(raw).translate(ARABIC_CHAR_MAP)
    m_ab_lead = LEADING_ABUBAKR_PREFIX_RE.match(unvoc0)
    if m_ab_lead and not ABU_BAKR_SIDDIQ_GUARD_RE.match(unvoc0):
        cut_o = _map_clean_pos_to_orig(raw, m_ab_lead.end(), include_trailing_diacritics=True)
        stripped = raw[cut_o:].lstrip(" ،,:؛.-ـ\"«\n")
        if len(normalize_ar(stripped).split()) >= 3:
            raw = stripped
            had_abubakr_lead = True

    unvoc = strip_diacritics(raw).translate(ARABIC_CHAR_MAP)

    # 1. Check Ziyadah secondary-chain pointer ('ثنا فلان ... بمثله، إلا أنه قال: «...»' / 'وذكر الحديث ولم يقل: ...')
    if ISNAD_START_CHECK_RE.match(unvoc[:120]) or re.match(r"^(?:غير\s+ان|الا\s+ان)\s+", unvoc):
        m_z = CHAIN_ZIYADAH_SPLIT_UNVOC_RE.search(unvoc[:420])
        if m_z:
            # Extract speaker from chain before pointer (or inherit from parent!)
            prefix_u = unvoc[: m_z.start()]
            sp_z, _, _ = _walk_isnad_chain(raw[: _map_clean_pos_to_orig(raw, m_z.start())], prefix_u)
            cut_o = _map_clean_pos_to_orig(raw, m_z.start(1))
            cand_z = raw[cut_o:].lstrip(" ،,:؛.-ـ\n")
            if len(normalize_ar(cand_z).split()) >= 2 and not ISNAD_LEAK_RE.search(normalize_ar(cand_z)[:80]):
                use_sp = sp_z if (sp_z and KNOWN_SAHABAH_RE.search(normalize_ar(sp_z))) else (inherited_sahabi or sp_z)
                return use_sp, _strip_trailing_lafz_note(cand_z), False, False

    # 2. Mu'allaq opener ('في خبر ...', 'وفي خبر ...', 'قد أمليت خبر ...', 'خبر ...', 'حديث ...')
    is_muallaq = had_abubakr_lead
    if MUALLAQ_OPEN_UNVOC_RE.match(unvoc) and not re.match(
        r"^(?:و\s*)?(?:حدثن|حدثناه|اخبرن|انبان|ثنا|ثناه|نا\b|ناه|انا\b|وهكذا\s+رواه|ورواه|رواه|روي\s+هذا\s+الخبر)",
        unvoc,
    ):
        # First check if a full connected isnad ('ناه / نا / ثنا / حدثنا / أخبرنا ...') follows the mu'allaq intro (#434)
        m_conn = re.search(
            r"(?:^|[\s،,:])((?:ناه|نا|ثنا|ثناه|حدثنا|حدثني|اخبرنا|اخبرني)\s+[\u0621-\u064A]+)",
            unvoc[:240],
        )
        if m_conn:
            sub_start_o = _map_clean_pos_to_orig(raw, m_conn.start(1))
            sub_raw = raw[sub_start_o:]
            sub_u = strip_diacritics(sub_raw).translate(ARABIC_CHAR_MAP)
            c_sp, c_cut, c_bare = _walk_isnad_chain(sub_raw, sub_u)
            if c_sp and c_cut > 0 and not c_bare:
                c_matn = sub_raw[_map_clean_pos_to_orig(sub_raw, c_cut) :].lstrip(" ،,:؛.-ـ\n")
                if len(normalize_ar(c_matn).split()) >= 4 and not ISNAD_LEAK_RE.search(normalize_ar(c_matn)[:85]):
                    return c_sp, _strip_trailing_lafz_note(c_matn), False, False

        is_muallaq = True
        anchor_m = PROPHET_ANCHOR_IK_RE.search(unvoc)
        q_pos = raw.find("«")
        if q_pos == -1:
            q_pos = raw.find('"')
        search_lim = len(unvoc)
        if anchor_m:
            search_lim = min(search_lim, anchor_m.start() + 2)
        if q_pos != -1:
            search_lim = min(search_lim, len(strip_diacritics(raw[:q_pos])))
        prefix_u = unvoc[: max(search_lim, 120)]
        sahabi = ""
        cut_u = 0
        an_ms = list(
            re.finditer(
                r"(?:عن|خبر|اخبار|حديث)\s+([^\n،:؛«\"﴿]{2,42}?)(?=\s*(?:،|:|«|\"|عن\s+(?:النبي|رسول)|ان\s+(?:النبي|رسول)|قال|قالت|فقال|فقالت|قلت|في\s+|صلي\s+|راي\s+|كان\s+|اعتكف\s+|ليس\s+|$))",
                prefix_u,
            )
        )
        for cand_m in reversed(an_ms):
            cs = _clean_speaker(
                raw[
                    _map_clean_pos_to_orig(raw, cand_m.start(1)) : _map_clean_pos_to_orig(
                        raw, cand_m.end(1), include_trailing_diacritics=True
                    )
                ]
            )
            if cs and not re.match(r"^(?:النبي|رسول|الذي|هذا)", normalize_ar(cs)):
                sahabi = cs
                cut_u = cand_m.end(1)
                break
        if sahabi and cut_u > 0:
            cut_o = _map_clean_pos_to_orig(raw, cut_u, include_trailing_diacritics=True)
            cand_matn = raw[cut_o:].lstrip(" ،,:؛.-ـ\n")
            if len(normalize_ar(cand_matn).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(cand_matn)[:80]):
                return sahabi, _strip_trailing_lafz_note(cand_matn), True, False
        if anchor_m:
            cut_o = _map_clean_pos_to_orig(raw, anchor_m.start())
            cand_matn = raw[cut_o:].lstrip(" ،,:؛.-ـ\n")
            if len(normalize_ar(cand_matn).split()) >= 3:
                return sahabi or inherited_sahabi, _strip_trailing_lafz_note(cand_matn), True, False
        if q_pos != -1:
            cand_matn = raw[q_pos:].strip()
            if len(normalize_ar(cand_matn).split()) >= 3:
                return sahabi or inherited_sahabi, _strip_trailing_lafz_note(cand_matn), True, False
        return sahabi or inherited_sahabi, _strip_trailing_lafz_note(raw), True, False

    # 3. Deterministic Forward Link-by-Link Isnad Walker (primary path for ~95% of Sahih Ibn Khuzaymah!)
    if ISNAD_START_CHECK_RE.match(unvoc[:160]):
        sp, cut_u, is_bare = _walk_isnad_chain(raw, unvoc)
        if is_bare:
            return sp, "", is_muallaq, True

        if sp and cut_u > 0:
            cut_o = _map_clean_pos_to_orig(raw, cut_u)
            cand = raw[cut_o:].lstrip(" ،,:؛.-ـ\n")
            cand_u = strip_diacritics(cand).translate(ARABIC_CHAR_MAP)

            # Handle 'قال: قال <SAHABI>:' right at the start of Matn (e.g. #317 قيس قال: قال جرير بن عبد الله:, #2250 مسروق قال: قال عبد الله:)
            m_ss = MATN_SECOND_SPEAKER_RE.match(cand_u)
            if m_ss and not KNOWN_SAHABAH_RE.search(normalize_ar(sp)):
                inner_sp = _clean_speaker(
                    cand[_map_clean_pos_to_orig(cand, m_ss.start(1)) : _map_clean_pos_to_orig(cand, m_ss.end(1), include_trailing_diacritics=True)]
                )
                if inner_sp and KNOWN_SAHABAH_RE.search(normalize_ar(inner_sp)):
                    sp = inner_sp

            # Handle residual 'قال: نا <SAHABI>:' or 'قال: حدثني <SAHABI>:' right after walker stopped (e.g. #165)
            cand_norm = normalize_ar(cand)
            if ISNAD_LEAK_RE.search(cand_norm[:85]) or re.match(r"^(?:قال\s*:?\s*)?(?:حدثن[اي]|اخبرن[اي]|ثنا|نا\b)\s+(?!رسول|النبي)", cand_norm):
                sub_sp, sub_cut, sub_bare = _walk_isnad_chain(cand, cand_u)
                if sub_bare:
                    return sub_sp or sp, "", is_muallaq, True
                if sub_sp and sub_cut > 0:
                    sub_o = _map_clean_pos_to_orig(cand, sub_cut)
                    sub_cand = cand[sub_o:].lstrip(" ،,:؛.-ـ\n")
                    if len(normalize_ar(sub_cand).split()) >= 2:
                        sp = sub_sp
                        cand = sub_cand
                        cand_norm = normalize_ar(cand)

            # Check if remainder is ONLY a pointer stub ('بمثله', 'نحوه', 'فذكر الحديث بتمامه')
            if len(cand_norm.split()) <= 6 and REF_STUB_TAIL_RE.search(cand_norm) and not ZIYADAH_IN_STUB_RE.search(cand):
                return sp, "", is_muallaq, True

            if len(cand_norm.split()) >= 2 and not ISNAD_LEAK_RE.search(cand_norm[:85]):
                return sp, _strip_trailing_lafz_note(cand), is_muallaq, False

    # 4. Fallback: shared extractor
    sp_fb, matn_fb = extract_sahabi_and_matn(raw)
    sp_fb = _clean_speaker(sp_fb) or inherited_sahabi
    return sp_fb, _strip_trailing_lafz_note(matn_fb), is_muallaq, False


def classify_ik_narration_type(
    *,
    matn_orig: str,
    matn_norm: str,
    sahabi_name: str,
    is_muallaq: bool,
    s0_text: str = "",
) -> NarrationType:
    matn_no_q = QURAN_BLOCK_RE.sub(" __QURAN__ ", matn_orig)
    matn_no_q_unvoc = strip_diacritics(expand_islamic_ligatures(matn_no_q)).translate(ARABIC_CHAR_MAP)

    has_prophet = bool(
        PROPHET_ANCHOR_IK_RE.search(matn_no_q_unvoc)
        or re.search(
            r"\b(?:يرفعه|رفعه|يبلغ\s+به|بلغ\s+به|روايه\s+قال|يا\s+رسول\s+الله|يا\s+نبي\s+الله|رسول\s+الله|النبي\s+صلي\s+الله|ابو\s+القاسم\s+صلي\s+الله|سنه\s+ابي\s+القاسم)\b",
            matn_norm,
        )
    )

    if has_prophet and QUDSI_UNVOC_RE.search(matn_no_q_unvoc):
        return "qudsi"

    if is_muallaq:
        return "muallaq"

    if has_prophet:
        return "marfu"

    s0_norm = normalize_ar(s0_text)
    if re.search(r"\bموقوف\b", s0_norm):
        return "mawquf"

    sp_norm = normalize_ar(sahabi_name)
    if KNOWN_SAHABAH_RE.search(sp_norm):
        return "mawquf"
    if KNOWN_SAHABAH_RE.search(matn_norm[:140]):
        return "mawquf"
    if KNOWN_TABIIN_RE.match(sp_norm):
        return "maqtu"
    if re.search(r"[\uFD41-\uFD45\uFD4D]|رضي\s+الله\s+عن", matn_orig[:120]):
        return "mawquf"
    return "mawquf" if sp_norm else "maqtu"


# ---------------------------------------------------------------------------
# 5. Internal Block Buffer & Main Parser Class
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class _IKRawBlock:
    hadith_num: str
    base_num: int | None
    vol: str | None
    page_num: int | None
    first_page_idx: int
    chapter_ar: str
    bab_has_reservation: bool
    body_lines: list[str] = field(default_factory=list)
    s0_comments: list[str] = field(default_factory=list)
    is_embedded_muallaq: bool = False


@register_parser
class IbnKhuzaymahParser(BaseBookParser):
    """Stage A isolated parser for Sahih Ibn Khuzaymah (turath_id=1446)."""

    book_id = 1446

    def _collect_blocks(self) -> tuple[list[_IKRawBlock], dict[int, list[str]]]:
        meta_headings = self.indexes.get("headings", [])
        l1_pages = {int(h["page"]) for h in meta_headings if int(h.get("level") or 2) == 1}
        meta_heading_pages = {int(h["page"]): h for h in meta_headings}

        current_kitab = ""
        current_bab = ""
        bab_has_reservation = False

        blocks: list[_IKRawBlock] = []
        orphan_s0_by_num: dict[int, list[str]] = {}
        seen_num_counts: dict[str, int] = {}
        latest_block_by_base: dict[int, _IKRawBlock] = {}

        def _chapter_path() -> str:
            if current_kitab and current_bab:
                return f"{current_kitab} > {current_bab}"
            return current_bab or current_kitab

        def _update_heading(raw_title: str, *, is_l1: bool = False) -> None:
            nonlocal current_kitab, current_bab, bab_has_reservation
            t_clean = clean_ik_text(raw_title).replace("\n", " ").strip()
            t_clean = re.sub(r"\s+", " ", t_clean)
            if not t_clean:
                return
            t_norm = normalize_ar(t_clean)
            if is_l1 or t_norm.startswith("كتاب "):
                short_k = re.split(r"[«\"]", t_clean, maxsplit=1)[0].strip()
                current_kitab = short_k or t_clean[:120]
                current_bab = ""
                bab_has_reservation = False
            else:
                current_bab = t_clean[:220]
                bab_has_reservation = bool(BAB_SELF_RESERVATION_RE.search(t_norm))

        def _open_block(
            raw_num_str: str,
            first_text: str,
            *,
            vol: str | None,
            page_num: int | None,
            page_idx: int,
            is_embedded: bool = False,
        ) -> _IKRawBlock:
            base_int = parse_arabic_int(raw_num_str)
            base_key = str(base_int) if base_int is not None else raw_num_str
            seen_num_counts[base_key] = seen_num_counts.get(base_key, 0) + 1
            hnum = base_key if seen_num_counts[base_key] == 1 else f"{base_key}/{seen_num_counts[base_key]}"
            blk = _IKRawBlock(
                hadith_num=hnum,
                base_num=base_int,
                vol=vol,
                page_num=page_num,
                first_page_idx=page_idx,
                chapter_ar=_chapter_path(),
                bab_has_reservation=bab_has_reservation,
                is_embedded_muallaq=is_embedded,
            )
            if first_text.strip():
                blk.body_lines.append(first_text.strip())
            blocks.append(blk)
            if base_int is not None:
                latest_block_by_base[base_int] = blk
            return blk

        def _attach_s0(s0_buf: list[str], active_blk: _IKRawBlock | None) -> None:
            txt = "\n".join(ln for ln in s0_buf if ln.strip()).strip()
            if not txt:
                return
            m = S0_NUM_RE.match(txt)
            if m:
                target_num = parse_arabic_int(m.group(1))
                if target_num is not None and target_num in latest_block_by_base:
                    latest_block_by_base[target_num].s0_comments.append(txt)
                    return
                if target_num is not None:
                    orphan_s0_by_num.setdefault(target_num, []).append(txt)
                    return
            if active_blk is not None:
                active_blk.s0_comments.append(txt)

        total_pages = len(self.pages)
        for idx0, pg in enumerate(self.pages):
            idx1 = idx0 + 1
            if idx1 == 1 or idx1 == total_pages:
                continue

            vol_val = pg.get("vol")
            vol = str(vol_val) if vol_val is not None else None
            page_raw = pg.get("page")
            page_num = parse_arabic_int(str(page_raw)) if page_raw is not None else None
            raw_text = html.unescape(str(pg.get("text") or ""))
            if not raw_text.strip():
                continue

            # Repair verified mid-name split on p=932 ('نا أَبُو بَكْرِ \n\n ٥٦٧ - بْنُ أَبِي مُلَيْكَةَ...')
            if idx1 == 932 and "٥٦٧ -" in raw_text:
                raw_text = re.sub(
                    r"^\s*نا\s+أَبُو\s+بَكْرِ\s*\n+\s*٥٦٧\s*[-–—]\s*",
                    "٥٦٧ - نا أَبُو بَكْرِ ",
                    raw_text,
                )

            # 1. Handle the 2 rare footnote separators (p=1565 and p=1942)
            if "_____" in raw_text:
                parts_fn = re.split(r"\n?\s*_{5,}\s*\n?", raw_text, maxsplit=1)
                body_part = parts_fn[0]
                fn_part = parts_fn[1].strip() if len(parts_fn) > 1 else ""
                if fn_part.startswith("<s0>"):
                    raw_text = f"{body_part}\n{fn_part}"
                else:
                    raw_text = body_part

            # 2. Extract headings (<span> OR unwrapped meta headings + p=3951) WITHOUT swallowing any 'N -' lines!
            work_lines: list[str] = []
            if "<span" in raw_text:
                for sm in TITLE_SPAN_RE.finditer(raw_text):
                    before_sp = raw_text[: sm.start()]
                    if before_sp.strip():
                        work_lines.extend(before_sp.splitlines())
                    inner_sp = sm.group(1)
                    title_parts: list[str] = []
                    hadith_parts: list[str] = []
                    in_embedded_hadith = False
                    for iln in inner_sp.splitlines():
                        if not in_embedded_hadith and HADITH_NUM_DASH_RE.match(iln):
                            in_embedded_hadith = True
                        if in_embedded_hadith:
                            hadith_parts.append(iln)
                        else:
                            title_parts.append(iln)

                    full_title_txt = " ".join(x.strip() for x in title_parts if x.strip())
                    after_sp = raw_text[sm.end() :]
                    after_lines = after_sp.splitlines()
                    same_line_tail = after_lines[0] if (after_sp and not after_sp.startswith("\n")) else ""
                    rest_after_lines = after_lines[1:] if same_line_tail else after_lines

                    if idx1 in EMBEDDED_BAB_MUALLAQ_PAGES:
                        combined_bab = (full_title_txt + " " + same_line_tail).strip() if same_line_tail else full_title_txt
                        m_emb = re.search(
                            r"(قَالَ\s+أَبُو\s+بَكْرٍ\s*[:،\"«\s]*(?:خَبَرُ|فِي\s+خَبَرِ).*|فِي\s+خَبَرِ\s+عَلِيِّ\s+بْنِ\s+أَبِي\s+طَالِبٍ.*)$",
                            combined_bab,
                        )
                        if m_emb:
                            _update_heading(combined_bab[: m_emb.start()], is_l1=(idx1 in l1_pages))
                            _open_block(
                                EMBEDDED_BAB_MUALLAQ_PAGES[idx1],
                                m_emb.group(1),
                                vol=vol,
                                page_num=page_num,
                                page_idx=idx1,
                                is_embedded=True,
                            )
                        else:
                            _update_heading(combined_bab, is_l1=(idx1 in l1_pages))
                        same_line_tail = ""
                    else:
                        if same_line_tail and not HADITH_NUM_DASH_RE.match(same_line_tail) and "<s0>" not in same_line_tail:
                            full_title_txt = (full_title_txt + " " + same_line_tail).strip()
                            same_line_tail = ""
                        _update_heading(full_title_txt, is_l1=(idx1 in l1_pages))

                    if hadith_parts:
                        work_lines.extend(hadith_parts)
                    if same_line_tail.strip():
                        work_lines.append(same_line_tail)
                    work_lines.extend(rest_after_lines)
                    break
            else:
                if idx1 in meta_heading_pages or idx1 == 3951:
                    raw_lns = raw_text.splitlines()
                    first_n = normalize_ar(raw_lns[0] if raw_lns else "")
                    if HEADING_START_RE.match(first_n):
                        # Split heading lines BEFORE first 'N -' hadith opener (recovers #2025 on p=3329 & #2388 on p=3951!)
                        t_lns: list[str] = []
                        h_lns: list[str] = []
                        in_h = False
                        for rln in raw_lns:
                            if not in_h and HADITH_NUM_DASH_RE.match(rln):
                                in_h = True
                            if in_h:
                                h_lns.append(rln)
                            else:
                                t_lns.append(rln)
                        _update_heading("\n".join(t_lns), is_l1=(idx1 in l1_pages))
                        if not h_lns:
                            continue
                        work_lines = h_lns
                    else:
                        work_lines = raw_lns
                else:
                    work_lines = raw_text.splitlines()

            if not any(ln.strip() for ln in work_lines):
                continue

            # 3. Unnumbered non-heading pages
            page_has_numbered = any(HADITH_NUM_DASH_RE.match(ln) for ln in work_lines if "<s0>" not in ln)
            if not page_has_numbered and "<s0>" not in raw_text:
                joined_plain = "\n".join(ln.strip() for ln in work_lines if ln.strip()).strip()
                norm_plain = normalize_ar(joined_plain)
                if LINGUISTIC_PAGE_RE.match(norm_plain):
                    continue
                if idx1 in UNNUMBERED_GAP_PAGE_MAP:
                    _open_block(
                        UNNUMBERED_GAP_PAGE_MAP[idx1],
                        joined_plain,
                        vol=vol,
                        page_num=page_num,
                        page_idx=idx1,
                    )
                    continue
                if UNNUMBERED_STANDALONE_RE.match(joined_plain) and blocks:
                    parent_base = str(blocks[-1].base_num) if blocks[-1].base_num is not None else blocks[-1].hadith_num
                    _open_block(
                        parent_base,
                        joined_plain,
                        vol=vol,
                        page_num=page_num,
                        page_idx=idx1,
                    )
                    continue
                if blocks:
                    blocks[-1].body_lines.append(joined_plain)
                continue

            # 4. Normal line-by-line parsing
            in_s0 = False
            s0_buf: list[str] = []
            saw_blank_in_s0 = False

            for ln in work_lines:
                ls = ln.strip()
                if not ls:
                    if in_s0:
                        saw_blank_in_s0 = True
                    continue
                if FOOTNOTE_SEP_LINE_RE.match(ls):
                    continue

                if "<s0>" in ls:
                    pre_s0, post_s0 = ls.split("<s0>", 1)
                    if pre_s0.strip() and not in_s0 and blocks:
                        blocks[-1].body_lines.append(pre_s0.strip())
                    if in_s0 and s0_buf:
                        _attach_s0(s0_buf, blocks[-1] if blocks else None)
                    in_s0 = True
                    saw_blank_in_s0 = False
                    s0_buf = [post_s0.strip()] if post_s0.strip() else []
                    continue

                if in_s0:
                    if BARE_PAGE_MARKER_LINE_RE.match(ls):
                        _attach_s0(s0_buf, blocks[-1] if blocks else None)
                        in_s0 = False
                        s0_buf = []
                        saw_blank_in_s0 = False
                        continue
                    m_nh = HADITH_NUM_DASH_RE.match(ls)
                    if m_nh:
                        rest_n = normalize_ar(m_nh.group(3))
                        if not S0_EDITOR_CONT_RE.match(rest_n):
                            _attach_s0(s0_buf, blocks[-1] if blocks else None)
                            in_s0 = False
                            s0_buf = []
                            saw_blank_in_s0 = False
                            _open_block(
                                m_nh.group(1),
                                m_nh.group(3),
                                vol=vol,
                                page_num=page_num,
                                page_idx=idx1,
                            )
                            continue
                    if saw_blank_in_s0:
                        ls_n = normalize_ar(ls)
                        if not S0_EDITOR_CONT_RE.match(ls_n) and re.match(
                            r"^(?:وروي|روي|ثنا|نا\b|حدثن|اخبرن|انبان|قال\s+ابو\s+بكر|وفي\s+حديث|فان\s+)",
                            ls_n,
                        ):
                            _attach_s0(s0_buf, blocks[-1] if blocks else None)
                            in_s0 = False
                            s0_buf = []
                            saw_blank_in_s0 = False
                            if blocks:
                                blocks[-1].body_lines.append(ls)
                            continue
                    s0_buf.append(ls)
                    saw_blank_in_s0 = False
                    continue

                if BARE_PAGE_MARKER_LINE_RE.match(ls):
                    continue
                m_h = HADITH_NUM_DASH_RE.match(ls)
                if m_h:
                    _open_block(
                        m_h.group(1),
                        m_h.group(3),
                        vol=vol,
                        page_num=page_num,
                        page_idx=idx1,
                    )
                    continue

                if blocks:
                    blocks[-1].body_lines.append(ls)

            if in_s0 and s0_buf:
                _attach_s0(s0_buf, blocks[-1] if blocks else None)

        return blocks, orphan_s0_by_num

    def parse(self) -> list[RawExtractedItem]:
        blocks, orphan_s0_by_num = self._collect_blocks()

        block_by_base: dict[int, _IKRawBlock] = {}
        for blk in blocks:
            if blk.base_num is not None and blk.base_num not in block_by_base:
                block_by_base[blk.base_num] = blk
        for num_k, c_list in orphan_s0_by_num.items():
            if num_k in block_by_base:
                block_by_base[num_k].s0_comments.extend(c_list)

        # Split embedded #2107 at tail of #2106 (p=3468)
        expanded_blocks: list[_IKRawBlock] = []
        for blk in blocks:
            if blk.hadith_num == "2106":
                joined = "\n".join(blk.body_lines)
                m_2107 = re.search(r"(قَالَ\s+أَبُو\s+بَكْرٍ\s*:\s*فِي\s+خَبَرِ\s+أَبِي\s+سَلَمَةَ.*)", joined, re.DOTALL)
                if m_2107:
                    blk.body_lines = [joined[: m_2107.start()].strip()]
                    expanded_blocks.append(blk)
                    expanded_blocks.append(
                        _IKRawBlock(
                            hadith_num="2107",
                            base_num=2107,
                            vol=blk.vol,
                            page_num=blk.page_num,
                            first_page_idx=blk.first_page_idx,
                            chapter_ar=blk.chapter_ar,
                            bab_has_reservation=blk.bab_has_reservation,
                            body_lines=[m_2107.group(1).strip()],
                            is_embedded_muallaq=True,
                        )
                    )
                    continue
            expanded_blocks.append(blk)
        blocks = expanded_blocks

        # Pass 1: Resolve primary verdicts for cross-ref inheritance
        resolved_verdicts: dict[int, tuple[GradeTier, str, list[str], str, str]] = {}
        pre_processed: list[dict[str, Any]] = []

        for blk in blocks:
            raw_body = clean_ik_text("\n".join(blk.body_lines))
            s0_joined = "\n".join(blk.s0_comments).strip()
            main_part, author_rem, ik_weak, ik_doubt = separate_ik_author_commentary(raw_body)
            pre_processed.append(
                {
                    "blk": blk,
                    "raw_body": raw_body,
                    "main_part": main_part,
                    "author_rem": author_rem,
                    "ik_weak": ik_weak,
                    "ik_doubt": ik_doubt,
                    "s0_joined": s0_joined,
                }
            )
            s0_body_norm = _norm_verdict(re.sub(r"^[٠-٩0-9]{1,5}\s*(?:[-–—]\s*|\s+)", "", s0_joined)) if s0_joined else ""
            s0_core = re.sub(r"^(?:قال\s+(?:الاعظمي|الالباني)\s*:?\s*|قال\s*:?\s*)", "", s0_body_norm).strip()
            is_xref = bool(s0_core and (S0_XREF_NUM_RE.match(s0_core) or S0_XREF_PREV_RE.match(s0_core)))
            if not is_xref and blk.base_num is not None:
                resolved_verdicts[blk.base_num] = classify_ibn_khuzaymah_verdict(
                    s0_joined,
                    bab_has_reservation=blk.bab_has_reservation,
                    ik_self_weak=ik_weak,
                    ik_self_doubt=ik_doubt,
                )

        # Pass 2: Build RawExtractedItem list
        items: list[RawExtractedItem] = []
        last_item_by_chapter = ""

        def _fold_into_prev(blk: _IKRawBlock, grade_tier: GradeTier, note: str) -> None:
            if items:
                items[-1].internal_takhrij.append(
                    {
                        "vol": blk.vol,
                        "page_num": blk.page_num,
                        "hadith_num": blk.hadith_num,
                        "chapter_ar": blk.chapter_ar,
                        "grade_tier": grade_tier,
                        "narration_type": items[-1].narration_type,
                        "note": note,
                    }
                )

        for idx, rec in enumerate(pre_processed):
            blk: _IKRawBlock = rec["blk"]
            raw_body: str = rec["raw_body"]
            main_part: str = rec["main_part"]
            s0_joined: str = rec["s0_joined"]
            ik_weak: bool = rec["ik_weak"]
            ik_doubt: bool = rec["ik_doubt"]

            if not raw_body:
                continue

            s0_body_norm = _norm_verdict(re.sub(r"^[٠-٩0-9]{1,5}\s*(?:[-–—]\s*|\s+)", "", s0_joined)) if s0_joined else ""
            s0_core = re.sub(r"^(?:قال\s+(?:الاعظمي|الالباني)\s*:?\s*|قال\s*:?\s*)", "", s0_body_norm).strip()

            grade_res: tuple[GradeTier, str, list[str], str, str] | None = None
            m_xr_num = S0_XREF_NUM_RE.match(s0_core) if s0_core else None
            if m_xr_num:
                tgt = int(m_xr_num.group(1))
                if tgt in resolved_verdicts:
                    gt, ga, gw, gn, dr = resolved_verdicts[tgt]
                    grade_res = (gt, ga, list(gw), f"إحالة إلى #{tgt}: {gn}"[:240], dr)
            elif s0_core and S0_XREF_PREV_RE.match(s0_core):
                if idx > 0 and pre_processed[idx - 1]["blk"].base_num in resolved_verdicts:
                    prev_n = pre_processed[idx - 1]["blk"].base_num
                    gt, ga, gw, gn, dr = resolved_verdicts[prev_n]
                    grade_res = (gt, ga, list(gw), f"إحالة إلى #{prev_n}: {gn}"[:240], dr)

            if grade_res is None:
                grade_res = classify_ibn_khuzaymah_verdict(
                    s0_joined,
                    bab_has_reservation=blk.bab_has_reservation,
                    ik_self_weak=ik_weak,
                    ik_self_doubt=ik_doubt,
                )

            grade_tier, auth_by, weak_list, grade_note, drop_reason = grade_res
            if blk.base_num is not None and blk.base_num not in resolved_verdicts:
                resolved_verdicts[blk.base_num] = grade_res

            # Fold pure cross-refs & pure fiqh-deduction numbered remarks (NO quoted Matn!)
            norm_full = normalize_ar(raw_body)
            if PURE_XREF_ONLY_RE.match(norm_full) and "«" not in raw_body and '"' not in raw_body:
                _fold_into_prev(blk, grade_tier, "pure_xref_folded")
                continue

            # Fold short 'بمثله / نحوه / بهذا / فذكر الحديث' ref-only stubs
            norm_main = normalize_ar(main_part)
            if (
                items
                and len(norm_main.split()) <= 52
                and REF_STUB_TAIL_RE.search(norm_main)
                and not ZIYADAH_IN_STUB_RE.search(main_part)
            ):
                _fold_into_prev(blk, grade_tier, "ref_stub_folded")
                continue

            inherited_sah = items[-1].sahabi_name if (items and blk.chapter_ar == last_item_by_chapter) else (items[-1].sahabi_name if items else "")
            sahabi, matn_orig, is_muallaq, is_bare_chain = extract_ik_speaker_and_matn(
                main_part,
                inherited_sahabi=inherited_sah,
            )
            if blk.is_embedded_muallaq:
                is_muallaq = True

            if is_bare_chain:
                _fold_into_prev(blk, grade_tier, "bare_chain_folded")
                continue

            matn_orig = clean_ik_text(matn_orig)
            matn_norm = normalize_ar(matn_orig)
            if len(matn_norm.split()) < 2:
                _fold_into_prev(blk, grade_tier, "short_stub_folded")
                continue

            narr_type = classify_ik_narration_type(
                matn_orig=matn_orig,
                matn_norm=matn_norm,
                sahabi_name=sahabi,
                is_muallaq=is_muallaq,
                s0_text=s0_joined,
            )

            if grade_tier == "mukhtalaf":
                weak_list = [w.strip() for w in weak_list if w.strip()][:3]
                if not weak_list:
                    weak_list = ["الألباني/الأعظمي (ت خزيمة)"]
                if not auth_by.strip():
                    auth_by = "ابن خزيمة (صحيحه)"
                formatted_w = format_mukhtalaf_weakeners(weak_list, max_items=3)
                if formatted_w and formatted_w not in grade_note:
                    grade_note = f"{grade_note} [مصحّح: {auth_by} | مضعّف: {formatted_w}]"[:280]
            else:
                weak_list = []

            item = self.make_item(
                hadith_num=blk.hadith_num,
                vol=blk.vol,
                page_num=blk.page_num,
                chapter_ar=blk.chapter_ar,
                sahabi_name=sahabi,
                matn_original=matn_orig,
                grade_tier=grade_tier,
                grade_authenticated_by=auth_by,
                grade_weakened_list=weak_list,
                grade_note_ar=grade_note,
                narration_type=narr_type,
                drop_reason=drop_reason,
                raw_footnote=s0_joined or rec["author_rem"],
            )
            items.append(item)
            last_item_by_chapter = blk.chapter_ar

        return items
