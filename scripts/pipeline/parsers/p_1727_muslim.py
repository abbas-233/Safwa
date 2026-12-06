"""Isolated Stage A parser for Sahih Muslim (turath_id=1727, rank 02).

Edition: Dar Ihya al-Turath al-Arabi / Isa al-Babi al-Halabi,
edited & numbered by Muhammad Fu'ad Abd al-Baqi (4 text volumes, printed pp. 1..2323).

Key empirical discoveries implemented (see 02_1727_muslim_structure_report.md):
  1. 100% of <hr> tags (3,023 / 3,023, strictly 1 per page) separate Muhammad Fu'ad Abd al-Baqi
     and Imam al-Nawawi's lexical/fiqh footnotes ('قال النووي': 0 before <hr>, 90 after <hr>).
     Splitting every page at <hr> (and '_________' on Muqaddimah p3..p10) yields zero commentary leak.
  2. Muqaddimah boundary (p1..p61):
     - Skips p1..p2 (editor preface), p3..p10 (Imam Muslim prose preface & Bab 1),
       p16..p17 & p20..p59 (unnumbered Muqaddimah critical athar & essays), and p60..p61
       (Kitab al-Iman opening Basmalah & invocation).
     - Preserves the 7 numbered prophetic Muqaddimah roots #1..#7 (p11..p15, p18..p19) with
       grade_authenticated_by='مسلم (المقدمة)', alongside the full main corpus p62..p7495 (#8..#3033).
  3. 100.00% numbering accountability across all 7,462 narrated chains and all 3,024 existing
     Abd al-Baqi roots in 1..3033 (9 numbers [937, 961, 1065, 1076, 1173, 1367, 1824, 2183, 2202]
     are absent from the 1955 printed edition itself):
     - Handles dual 'ch - (root)', paren-first '(root) -', marginal 'م' variants
       ('ch م - (root)', 'ch - م N - (root)', 'ch - م-N - (root)', '(root - م)', 'م (root)',
       inline p4666 'م ١ - (١٨٢٩)'), slash dual roots ('1697-1698', '1487-1488', '2913-2914',
       '2934-2935'), OCR paren typos (p872, p1272, p1768, p2964, p3308), stray punctuation (p383 '؟.'),
       spaced digits (p5652 '٦ ٥'), underscore dash (p5875 '٤_'), 13 verified root-number OCR typos,
       2 standalone unnumbered follow-up chains (p335, p340), 17 mid-page unnumbered follow-up chains
       after completed Matns, and 1 multi-page continuation (p5756 stitched into p5755).
  4. High-precision hybrid isnad stripper built for Abd al-Baqi's layout:
     - Collapses inline printed page numbers '⦗N⦘' into spaces so isnads never fracture across page breaks.
     - Handles 1,801 Tahwil ('ح') switches (taking the chain after the LAST 'ح' before the Matn),
       masks parenthetical editorial/transmission glosses ('(واللفظ لفلان)', '(يعني ابن عيينة)',
       '(قال يحيى: أخبرنا...)') with length-preserving spaces so index mapping stays exact,
       exploits Abd al-Baqi's 'Newline-Before-Matn' (75.5%) & semicolon-after-Sahabi convention,
       guarantees zero mid-word cuts, strips Zuhri-style narration verbs ('أخبره / حدثه / يحدث')
       out of sahabi_name, and inherits Sahabi for unchained serial narrations (Jabir #3007..#3014,
       Zaynab triad #1487..#1489) and 'بهذا الإسناد' Ziyadah chains.
  5. Separates trailing Imam Muslim ('قال [أبو الحسين] مسلم [بن الحجاج]:' & '(قال مسلم)') and
     transmitter Abu Ishaq Ibrahim ibn Sufyan ('قال أبو إسحاق [إبراهيم]:') remarks from matn_original
     into grade_note_ar / raw_footnote while preserving inline isnad glosses (p1293 #597),
     narrator Muslim al-Qurri (#1238/2), opening Mu'allaqat, and Ibrahim al-Nakha'i's inline Matn glosses.
  6. Two-pass ref-only folding: folds BOTH backward- and forward-referencing pure ref-only secondary
     chains ('بمثله / نحوه / بهذا الإسناد / بإسناد فلان / بالإسنادين كليهما / واقتص الحديث / أملاه علينا إملاء')
     and source-damaged empty stubs (p114 #21/4) into their parent root hadith's internal_takhrij
     while preserving every single Ziyadah intact.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import html
import re
from typing import Any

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
from scripts.pipeline.local_dedupe import content_tokens

# Markup splitters
UNDERSCORE_SEP_RE = re.compile(r"\n?\s*_{5,}\s*\n?")
HR_SPLIT_RE = re.compile(r"<hr\s*/?>", re.IGNORECASE)
TITLE_SPAN_FULL_RE = re.compile(
    r'<span\s+data-type="title"([^>]*)>(.*?)</span>(\s*\.)?',
    re.DOTALL | re.IGNORECASE,
)
DATA_LEVEL_RE = re.compile(r'data-level="(\d+)"', re.IGNORECASE)
# Keep newline if '⦗N⦘' immediately precedes a new marginal header 'م (root)' or numbered header
INLINE_PAGE_NUM_BEFORE_HDR_RE = re.compile(
    r"\s*⦗[^⦘]*⦘\s*\n(?=\s*(?:م(?:\s*[٠-٩0-9]{1,2})?\s*[-–—]?\s*\(\s*[٠-٩0-9]{1,4}\s*\)|"
    r"[٠-٩0-9]{1,4}\s*[-–—]\s*\(\s*[٠-٩0-9]{1,4}\s*\)|"
    r"\(\s*[٠-٩0-9]{1,4}\s*\)\s*[-–—]|"
    r"وحَدَّثَن|وحدثن))"
)
# Otherwise collapse '⦗N⦘' AND its surrounding artificial page-break newlines into a single space!
INLINE_PAGE_NUM_COLLAPSE_RE = re.compile(r"\s*⦗[^⦘]*⦘\s*")
BISMILLAH_ONLY_RE = re.compile(r"^(?:﷽|بسم\s+الله\s+الرحمن\s+الرحيم)\.?\s*$")

# Inline marginal header discovered on p4666 ('... عن نافع.  م ١ - (١٨٢٩) قال أبو إسحاق:')
INLINE_MARGINAL_SPLIT_RE = re.compile(
    r"([\.\)\"»؟!])\s+(م\s*(?:[٠-٩0-9]{1,2}\s*[-–—]?\s*)?\(\s*[٠-٩0-9]{1,4}\s*\))"
)

# Master line-start header matcher covering 100% of Abd al-Baqi Sahih Muslim formats:
#   1. ch [م[-N]] - (root[/root2]) [م]  (including spaced digits '٦ ٥', underscore '٤_', slash '١٠٦/ ١٠٧',
#      OCR missing '(' as '٠root)', OCR stray '٠ (root)', OCR closing ')' as '٩')
#   2. (root[/root2] [- م]) [-] [م[-N]]
#   3. م [N] [-] (root)  (46 standalone 'م (N)' headers + p4666 'م ١ - (١٨٢٩)')
#   4. ch - <isnad>  (p4779 missing '(١٨٦٩)')
MUSLIM_HEADER_RE = re.compile(
    r"^[؟\.\s]*(?:"
    # Form A: chapter_num + optional م + root paren (or OCR variant)
    r"(?P<ch>[٠-٩0-9]{1,4}(?:\s+[٠-٩0-9])?(?:\s*/\s*[٠-٩0-9]{1,4})?)"
    r"(?:\s*[-–—]?\s*(?P<m1>م(?:\s*[-–—]?\s*[٠-٩0-9]{1,2})?)\s*)?"
    r"\s*[-–—_]?\s*(?:٠\s*)?"
    r"(?:\(\s*(?P<rt1>[٠-٩0-9]{1,5}(?:\s*/\s*[٠-٩0-9]{1,5})?)\s*[\)٩]|(?P<rt_ocr_open>٠[٠-٩0-9]{1,4})\))"
    r"(?:\s*[-–—]?\s*(?P<m1_after>\(\s*م\s*\)|م(?:\s*[-–—]\s*[٠-٩0-9]{1,2})?)(?=\s))?"
    r"|"
    # Form B: paren-first '(root) [- م]'
    r"\(\s*(?P<rt2>[٠-٩0-9]{1,5}(?:\s*/\s*[٠-٩0-9]{1,5})?)(?:\s*[-–—]\s*(?P<m_in>م))?\s*[\)٩]"
    r"\s*[-–—]?\s*(?P<m2>\(\s*م\s*\)|م(?:\s*[-–—]\s*[٠-٩0-9]{1,2})?(?=\s))?"
    r"|"
    # Form C: leading marginal 'م (١٥٠)' or 'م ١ - (١٨٢٩)'
    r"(?P<m3>م(?:\s*[٠-٩0-9]{1,2})?)\s*[-–—]?\s*\(\s*(?P<rt3>[٠-٩0-9]{1,4})\s*\)"
    r"|"
    # Form D: rootless chapter num right before isnad (p4779: '٩٤ - وحَدَّثَنَا...')
    r"(?P<ch_only>[٠-٩0-9]{1,4})\s*[-–—]\s*(?=(?:و?حَدَّثَن|و?حدثن|و?أَخْبَرَن|و?أخبرن))"
    r")\s*[-–—]?\s*(?P<rest>.*)$"
)

# Verified printed/OCR root-number corrections in 1727.json (confirmed by monotonic neighbors)
VERIFIED_ROOT_OCR_FIXES: dict[tuple[int, int | None], int] = {
    (636, 399): 299,
    (1838, 722): 822,
    (1839, 722): 822,
    (2399, 1566): 1066,
    (2403, 1078): 1068,
    (4337, 1689): 1683,
    (4779, None): 1869,
    (5946, 3409): 2309,
    (6314, 2383): 2483,
    (6338, 2195): 2495,
    (6505, 4575): 2575,
    (6616, 2602): 2620,
    (6971, 2880): 2780,
    (6972, 2880): 2780,
}

# Muqaddimah pages containing the 7 numbered prophetic roots (1..7)
MUQADDIMAH_NUMBERED_PAGES: frozenset[int] = frozenset({11, 12, 13, 14, 15, 18, 19})

# Unnumbered follow-up page opener (p335, p340) & mid-page unnumbered follow-up chain opener
UNNUMBERED_ISNAD_PAGE_START_RE = re.compile(
    r"^(?:و?حَدَّثَن|و?حدثن|و?أَخْبَرَن|و?أخبرن|و?أَنْبَأَن|و?أنبأن)"
)
MIDPAGE_SECOND_CHAIN_START_RE = re.compile(
    r"^(?:و?حَدَّثَن(?:ا|ي|يه|اه|َ|ِ)|و?حدثن(?:ا|ي|يه|اه))"
)

# OCR typo normalization for isnad verb scanning ONLY (never alters vocalized output!)
ISNAD_VERB_OCR_FIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bوحجدثني(ه)?\b"), r"وحدثني\1"),
    (re.compile(r"\bححدثن([اي])\b"), r"حدثن\1"),
    (re.compile(r"\bحدثا\b"), "حدثنا"),
    (re.compile(r"\bحدتنا\b"), "حدثنا"),
    (re.compile(r"\bحدنا\b"), "حدثنا"),
    (re.compile(r"\bحدثن(?=\s)"), "حدثنا"),
    (re.compile(r"\bيهذا\s+الاسناد\b"), "بهذا الاسناد"),
    (re.compile(r"\bبهذ\s+الاسناد\b"), "بهذا الاسناد"),
    (re.compile(r"\bبهذا\s+اسناد\b"), "بهذا الاسناد"),
)

# Explicit Mu'allaq openings in Sahih Muslim (e.g. p765, p1297, p3919, p4059, p4361, p5899)
MUSLIM_MUALLAQ_OPEN_RE = re.compile(
    r"^(?:قال\s+ابراهيم\s*:\s*)?(?:قال\s+مسلم\s*:\s*(?:و?روي|و?حدثت\s+عن)|"
    r"و?رواه\s+الليث|و?روي\s+الليث)"
)

# Opening wrapper prefixes before the main isnad chain (stripped as part of isnad)
OPENING_WRAPPER_UNVOC_RE = re.compile(
    r"^(?:"
    r"ح\s+(?=(?:و?(?:حدثن|حجدثن|ححدثن|حدنا|حدثا|اخبرن|انبان|قال)))|"
    r"(?:قال\s+ابراهيم\s*:\s*)?قال\s+(?:ابو\s+الحسين\s+)?مسلم\s*:\s*(?=(?:و?(?:روي|حدثت|قرات|حدثن|اخبرن)))|"
    r"قال\s+(?:الشيخ\s+)?(?:ابو\s+اسحاق(?:\s*[،,]?\s*ابراهيم(?:\s+بن\s+محمد)?)?|ابو\s+احمد|ابراهيم)\s*[:\.]?\s*(?=(?:و?(?:حدثن|ححدثن|حدنا|اخبرن)))|"
    r"وفي\s+حديث\s+[^\.\n:]{2,35}[\.:]?\s*(?=قال\s*:\s*سمعت\s+)|"
    r"(?:ابو\s+خيثمه\s+زهير\s+بن\s+حرب|عبيد\s+الله\s+بن\s+عمر\s+القواريري)\s*\.\s*(?=حدثن)"
    r")"
)

# Trailing Imam Muslim & Abu Ishaq (Ibrahim b. Sufyan) & al-Juludi remarks AFTER Matn
# Note: requires sentence boundary [.!؟"») \n] before '(قال مسلم)' / 'قال مسلم:' so
# narrator Muslim al-Qurri ('قال شعبة: قال مسلم:') after ':' is NEVER touched!
TRAILING_MUSLIM_REMARK_RE = re.compile(
    r"(?:[\.\!\؟\"»\)\n]\s*)"
    r"(\(?\s*قال\s+(?:"
    r"(?:ابو\s+الحسين\s+)?مسلم(?:\s+بن\s+الحجاج)?\s*\)?\s*:?|"
    r"ابو\s+اسحاق(?:\s+ابراهيم)?\s*\)?\s*:|"
    r"ابو\s+احمد\s*:\s*قال\s+ابراهيم\s*:"
    r").*)$",
    re.DOTALL,
)

# Parenthetical isnad glosses inside Sahih Muslim chains (length-masked during Sahabi scan!)
PAREN_ISNAD_GLOSS_UNVOC_RE = re.compile(
    r"\(\s*(?:واللفظ|اللفظ|يعني|وهو\s+ابن|وهو\s+ابو|وهما|كلاهما|جميعا|فيما\s+قري\s+عليه|"
    r"قال\s+(?:مسلم|ابو\s+الحسين|يحيي|اسحاق|ابن\s+|ابو\s+|قتيبه|زهير|عمرو|عبد|سعيد|بشر|محمد|عثمان|علي|الشيباني|ابراهيم)|"
    r"يقال\s+له|المكي|المدني|البصري|الكوفي)[^\)]{0,95}\)"
)
DASH_ISNAD_GLOSS_UNVOC_RE = re.compile(
    r"[\-ـ]\s*(?:واللفظ|اللفظ)\s+[^\-ـ\n]{2,45}[\-ـ]"
)

# Tahwil switch 'ح' in Sahih Muslim (1,801 occurrences!)
TAHWIL_MUSLIM_RE = re.compile(
    r"(?:^|[\s\.\،,:؛\-])(?:\(\s*ح\s*\)|ح)(?:[\s\.\،,:؛\-\n]+"
    r"(?:و?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|قرات|قال\s*:\s*حدثن[اي]|قال\s+حدثن[اي]|قال\s+اخبرن[اي]|عن\s)))\b"
)

# Prophetic & Matn anchors
PROPHET_ANCHOR_UNVOC_RE = re.compile(
    r"(?:عن|ان)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
    r"(?:قال|قالت|سمعت|رايت|سالت|كان|كانت|نهي|نهانا|امر|امرنا|صلي|خطب|قضي|بعث|توضا|دخل|خرج|جاء|اتي)\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
    r"(?:رسول\s+الله|النبي|نبي\s+الله)\s*[\uFDFA\uFD4C]|"
    r"[\uFDFA\uFD4C]"
)
PROPHET_ANCHOR_NORM_RE = re.compile(
    r"(?:رسول\s+الله|النبي|صلي\s+الله\s+عليه\s+وسلم|نبي\s+الله|يرفعه|مرفوعا)"
)

# Qudsi detector (with ﴿...﴾ replaced by __QURAN__ first so Quranic quotations NEVER false-match!)
QURAN_PLACEHOLDER_RE = re.compile(r"﴿[^﴾]*﴾")
QUDSI_UNVOC_RE = re.compile(
    r"(?:يرويه\s+عن\s+ربه|فيما\s+يروي\s+عن\s+(?:الله|ربه)|فيما\s+يرويه\s+عن\s+(?:الله|ربه)|"
    r"فيما\s+يحكي\s+عن\s+ربه|"
    r"(?<!كما )(?<!التي )(?<!الذي )(?<!اللتان )(?<!فبذلك )(?<!ما قلت لكم )"
    r"(?:قال|يقول)\s+الله\s+(?:تعالي|عز\s+وجل|تبارك\s+وتعالي|سبحانه\s+وتعالي)"
    r"(?!\s*(?:فيه|في\s+(?:كتابه|القران|الكتاب)|له|لها|لهما|لهم|لنبيه(?:\s+صلي\s+الله\s+عليه\s+وسلم)?)?"
    r"\s*[\-–—:،«\"\sو]*(?:﴿|__QURAN__|في\s+القران|فلن\s+اكذب|لا\s+تجهر\s+بصلاتك))|"
    r"(?<!ماذا )(?:قال|يقول)\s+ربكم\b(?!\s*[؟\?])|"
    r"(?<!كما )(?<!التي )(?<!الذي )(?<!اللتان )(?<!فبذلك )قال\s+تبارك\s+وتعالي"
    r"(?!\s*(?:فيه|في\s+(?:كتابه|القران|الكتاب)|له|لها|لهما|لهم|لنبيه(?:\s+صلي\s+الله\s+عليه\s+وسلم)?)?"
    r"\s*[\-–—:،«\"\sو]*(?:﴿|__QURAN__|في\s+القران|فلن\s+اكذب)))"
)

# Isnad opener & isnad-line continuation detectors
ISNAD_START_NORM_RE = re.compile(
    r"^(?:و?حدثن[اي]|و?اخبرن[اي]|و?انبان[اي]|و?حدثت\b|و?قرات\s+علي|و?روي\s+|و?رواه\s+|"
    r"سمعت\s+\S+\s+(?:يحدث|يقول\s*:\s*سمعت)|"
    r"قال\s+[^:\n]{2,35}\s*:\s*(?:و?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|سمعت|قال\s+)))"
)
L1_ISNAD_CONT_NORM_RE = re.compile(
    r"^(?:"
    r"و?حدثن[اي]|و?اخبرن[اي]|و?انبان[اي]|و?حدثت\b|"
    r"و?عن\s+(?!النبي\b|رسول\s+الله\b|نبي\s+الله\b)|"
    r"(?:كلهم|كلاهما|جميعا|كل\s+هؤلاء)\s+عن\b|"
    r"(?:قالا|قالوا)(?:\s+جميعا)?\s+(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|سمعن)|"
    r"(?:سمع|سمعت)\s+(?!رسول\s+الله\b|النبي\b|نبي\s+الله\b)\S+(?:\s+\S+){0,4}\s+(?:يقول|يحدث)"
    r")"
)

# Chain-pointer with Ziyadah (ONLY valid when prefix is pure isnad with NO Matn quote/story!)
POINTER_PHRASE_UNVOC = (
    r"(?:"
    r"(?:بهذا|يهذا|بهذ)\s+الاسناد|بهذا\s+اسناد|باسناده|باسنادهم|باسنادهما|"
    r"في\s+هذا\s+الاسناد|علي\s+هذا\s+الاسناد|بمثل\s+هذا\s+الاسناد|"
    r"بالاسنادين(?:\s+(?:كليهما|جميعا))?|"
    r"باسناد\s+[^\.\n،:؛\"«﴿]{2,45}|"
    r"كروايه\s+[^\.\n،:؛\"«﴿]{2,35}(?:\s+باسناده)?|"
    r"بهذا\s+الحديث|في\s+هذا\s+الحديث|في\s+هذه\s+القصه|بهذه\s+القصه|"
    r"(?:بمثل|مثل|نحو|بنحو|بمعني|مثل\s+معني|بمثل\s+معني)\s+حديث(?:هم|هما|ه|\s+[^\.\n،:؛\"«﴿\(]{2,42})?|"
    r"بمثله|مثله|نحوه|بنحوه|بمعناه|بمثل\s+معناه|بهذا\s+المعني|في\s+معناه"
    r")"
)
CHAIN_POINTER_ZIYADAH_UNVOC_RE = re.compile(
    r"^(?P<pre>[^\n\"«﴿]{4,460}?" + POINTER_PHRASE_UNVOC + r")"
    r"(?:\s*[\.،,:؛]?\s*(?:مثله|بمثله|نحوه|بنحوه|بمعناه|بمثل\s+معناه|في\s+معناه|سواء|الحديث|بقصته|بطوله|واسناده|باسناده|"
    r"(?:بمثل|مثل|نحو|بنحو|بمعني|بمثل\s+معني)\s+حديث(?:هم|هما|ه|\s+[^\.\n،:؛\"«﴿\(]{2,38})?))*"
    r"\s*[\.،,:؛\-\n]*\s*"
    r"(?P<ziy>(?:"
    r"غير\s+ان(?:ه|ها|هم)?\b|الا\s+ان(?:ه|ها|هم)?\b|"
    r"و?زاد(?:\s+فيه|\s+في|\s+علي|\s+[^\.\n:]{1,25})?|و?زادت|وزادني|"
    r"و?ليس\s+في\s+(?:حديث(?:ه|هم|هما|\s+\S+)?|روايت(?:ه|هم|هما)|ه)|"
    r"ولم\s+يذكر|ولم\s+يقل|واتفق\s+لفظ\b|"
    r"فاما\s+|واما\s+|"
    r"و?في\s+(?:حديث(?:ه|هم|هما|\s+\S+)?|روايت(?:ه|هم|هما)|روايه\s+\S+|بعض)|وفيه\s*:|"
    r"و?حديث\s+\S+(?:\s+\S+)?\s+(?:اتم|اكمل|اطول|ازيد|اشبع)|"
    r"و?قال(?:\s+فيه|\s+في\s+حديثه|\s+في\s+روايته|\s+[^\.\n:]{1,25})?\s*[:\"«]|"
    r"و?قال\s+[^\.\n]{3,}|و?قالت|ف?قال\s*:|"
    r"ولفظه|ثم\s+قرا|ثم\s+يقول|ويقول|كما\s+قال\s+|\"|«|\([^\)]{8,}\)).*)$",
    re.DOTALL,
)

# Ziyadah signals (prevent folding chains that add ANY textual variant/gloss/omission note!)
ZIYADAH_SIGNAL_NORM_RE = re.compile(
    r"(?:غير\s+انه|غير\s+ان\b|الا\s+انه|الا\s+ان\b|وزاد\b|زاد\s+فيه|زاد\s+في\b|وزادت|"
    r"وقال\s+فيه|وفي\s+حديثه|وفي\s+روايته|وقال\s+في\s+حديثه|وقال\s+في\s+روايته|"
    r"وفي\s+حديث\s+\S+|في\s+روايه\s+\S+|وفيه\s*:|ولفظه|قالت\s+فيه|فزاد|وزادني|ثم\s+قرا|ثم\s+يقول|"
    r"ولم\s+يذكر|ولم\s+يقل|ليس\s+فيه|وليس\s+في\s+(?:حديث|رواي)|يزيد\s+فيه|بزياده|وزياده|"
    r"وفي\s+بعضه|وفيه\s+بعض\s+زياده|فاما\s+|واما\s+|واتفق\s+لفظ\b|"
    r"وحديث\s+\S+(?:\s+\S+)?\s+(?:اتم|اكمل|اطول|ازيد|اشبع))"
)

# Pure ref-only Matn pattern (evaluated AFTER isnad stripping -> folds into parent root's internal_takhrij!)
PURE_REF_MATN_NORM_RE = re.compile(
    r"^(?:(?:قال|قالت|يقول|تقول|ان|عن|سمعت|سمع|يرفعه|رفعه|باسناده|بهذا\s+الاسناد|يهذا\s+الاسناد|"
    r"بهذ\s+الاسناد|بهذا\s+اسناد|في\s+هذا\s+الاسناد|بالاسنادين|كليهما|جميعا|كلهم|كل\s+هؤلاء|"
    r"باسنادهم|باسنادهما|باسناديهم|رسول\s+الله|النبي|نبي\s+الله|صلي\s+الله\s+عليه\s+وسلم|"
    r"فذكر|وذكر|ذكر|ذكروا|ساق|وساق|اقص|واقتص|اقتص|الحديث|هذا\s+الحديث|حديثه|بحديثه|بقصته|"
    r"في\s+هذا\s+الحديث|ايضا|وهو|في\s+الحديث|قال\s+ابو\s+\S+|ان\s+ابا\s+\S+\s+قال)\s+)*"
    r"(?:بمثله|مثله|نحوه|بنحوه|بمعناه|معناه|في\s+معناه|بذلك|بمثل\s+هذا|بنحو\s+هذا|مثل\s+هذا|نحو\s+هذا|"
    r"بهذا|بهذا\s+الاسناد|يهذا\s+الاسناد|بهذ\s+الاسناد|بهذا\s+اسناد|"
    r"باسناده|بهذا\s+الحديث|بهذه\s+القصه|نحو\s+هذه\s+القصه|مثل\s+هذه\s+القصه|"
    r"بمثل\s+هذا\s+الاسناد|بمثل\s+هذا\s+الحديث|نحو\s+هذا\s+الحديث|مثل\s+هذا\s+الحديث|"
    r"بمثل\s+ذلك|بنحو\s+ذلك|مثل\s+ذلك|نحو\s+ذلك|بهذا\s+المعني|بمثل\s+معناه|مثل\s+معناه|"
    r"بالاسنادين(?:\s+(?:كليهما|جميعا))?(?:\s+(?:بمثله|مثله|نحوه|بنحوه|نحو\s+حديث\s+\S+(?:\s+\S+){0,3}|كروايه\s+\S+(?:\s+\S+){0,3}))?|"
    r"باسناد\s+\S+(?:\s+\S+){0,7}|"
    r"(?:بمثل|مثل|نحو|بنحو|بمعني|مثل\s+معني|بمثل\s+معني|كروايه|كحديث)\s+(?:حديث|روايه)(?:\s+\S+){0,9}|"
    r"(?:بمثل|مثل|نحو|بنحو|بمعني)\s+حديث(?:هم|هما|ه)|"
    r"فذكر(?:وا)?\s+(?:الحديث|نحوه|مثله|معناه|بمثله|بنحوه|هذا\s+الحديث)(?:\s+(?:بطوله|بقصته|سواء|مختصرا|نحوه|بمثله))?|"
    r"وذكر(?:وا)?\s+(?:الحديث|نحوه|مثله|معناه|بمثله|بنحوه|هذا\s+الحديث)(?:\s+(?:بطوله|بقصته|سواء|مختصرا|نحوه|بمثله))?|"
    r"(?:و?ساق|و?اقتص)(?:وا)?\s+الحديث(?:\s+(?:بمثله|بنحوه|بمعناه|بقصته|بطوله|بمثل\s+حديث\s+\S+))?|"
    r"الحديث\s+(?:بمثله|بنحوه|بمعناه|بقصته|بطوله)|"
    r"فذكره|وذكره|مثله\s+سواء|بمثله\s+سواء|نحوه\s+سواء|بنحوه\s+سواء|بهذا\s+سواء|"
    r"املاه\s+علينا\s+املاء|"
    r"عن\s+النبي\s+صلي\s+الله\s+عليه\s+وسلم|عن\s+رسول\s+الله\s+صلي\s+الله\s+عليه\s+وسلم)"
    r"(?:\s+(?:سواء|ايضا|بطوله|بقصته|مختصرا|بمعناه|ومعناه|في\s+معناه|بمثل\s+معناه|واسناده|باسناده|مثله|بمثله|نحوه|بنحوه|ونحوه|ومثله|"
    r"يعني\s+حديث\s+\S+(?:\s+\S+){0,2}|في\s+حديث\s+\S+(?:\s+\S+){0,2}|عن\s+\S+(?:\s+\S+){0,4}))*$"
)

# Source-damaged empty-Matn stub (e.g. p114 #21/4 where raw text literally stops at 'أن رسول الله ﷺ قال:')
EMPTY_PROPHET_INTRO_STUB_RE = re.compile(
    r"^(?:ان\s+|عن\s+)?(?:رسول\s+الله|النبي|نبي\s+الله)\s*(?:صلي\s+الله\s+عليه\s+وسلم\s*)?(?:قال|يقول)?$"
)

# Trailing narration verbs attached to Sahabi names in Zuhri/Ibn Shihab chains ('أبا هريرة أخبره', 'عمران يحدث')
TRAILING_NARRATION_VERB_VOC_RE = re.compile(
    r"\s+(?:أ[\u064B-\u065F]*خ[\u064B-\u065F]*ب[\u064B-\u065F]*ر[\u064B-\u065F]*(?:ه[\u064B-\u065F]*م[\u064B-\u065F]*ا|ه[\u064B-\u065F]*م|ه[\u064B-\u065F]*ا|ه[\u064B-\u065F]*|ا[\u064B-\u065F]*ه[\u064B-\u065F]*|ت[\u064B-\u065F]*ه[\u064B-\u065F]*م|ت[\u064B-\u065F]*ه[\u064B-\u065F]*ا|ت[\u064B-\u065F]*ه[\u064B-\u065F]*|ن[\u064B-\u065F]*ي|ن[\u064B-\u065F]*ا)|"
    r"ح[\u064B-\u065F]*د[\u064B-\u065F]*ث[\u064B-\u065F]*(?:ه[\u064B-\u065F]*م[\u064B-\u065F]*ا|ه[\u064B-\u065F]*م|ه[\u064B-\u065F]*ا|ه[\u064B-\u065F]*|ا[\u064B-\u065F]*ه[\u064B-\u065F]*|ت[\u064B-\u065F]*ه[\u064B-\u065F]*م|ت[\u064B-\u065F]*ه[\u064B-\u065F]*ا|ت[\u064B-\u065F]*ه[\u064B-\u065F]*)|"
    r"[يت][\u064B-\u065F]*ح[\u064B-\u065F]*د[\u064B-\u065F]*ث[\u064B-\u065F]*(?:\s+[^\s]+)?|"
    r"[يت][\u064B-\u065F]*خ[\u064B-\u065F]*ب[\u064B-\u065F]*ر[\u064B-\u065F]*|"
    r"[يت][\u064B-\u065F]*ذ[\u064B-\u065F]*ك[\u064B-\u065F]*ر[\u064B-\u065F]*|"
    r"[يت][\u064B-\u065F]*ق[\u064B-\u065F]*و[\u064B-\u065F]*ل[\u064B-\u065F]*|"
    r"ف[\u064B-\u065F]*ي[\u064B-\u065F]*\s+ح[\u064B-\u065F]*د[\u064B-\u065F]*ي[\u064B-\u065F]*ث[\u064B-\u065F]*ه[\u064B-\u065F]*(?:\s+ه[\u064B-\u065F]*ذ[\u064B-\u065F]*ا)?|"
    r"ف?ق[\u064B-\u065F]*ا[\u064B-\u065F]*ل[\u064B-\u065F]*(?:ت[\u064B-\u065F]*|ا[\u064B-\u065F]*)?)\s*$"
)

# Non-Sahabi guard words & forbidden substrings inside sahabi_name
# NOTE: NEVER put normalized 'علي' in BAD_SAHABI_START/END because 'عَلِيّ' (Ali ibn Abi Talib!) normalizes to 'علي'!
NON_SAHABI_WORDS_RE = re.compile(
    r"^(?:النبي|رسول الله|نبي الله|رسول|الله|ربه|قوله|حديث|باب|شيء|الناس|القوم|رجل|امراه|"
    r"الصلاه|الزكاه|الصوم|الحج|الوضوء|الغسل|البيع|النكاح|الطلاق|هذا الحديث|الحديث|الاسناد|"
    r"هذه الايه|الايه|القران|تذكر هذا|يعلموا|"
    r"انه|انها|انما|لا|ما|من|قد|كان|لما|اذا|ليس|بينما|بينا|هذا|هذه|ذلك|تلك|الذي|التي)$"
)
FORBIDDEN_IN_SAHABI_RE = re.compile(
    r"\b(?:رسول\s+الله|النبي|نبي\s+الله|رسول|الحديث|الاسناد|الايه|القران|انزلت|تلا|قول\s+الله|"
    r"كذب\s+علي|اعطي\s+رهطا|مر\s+علي|التقي\s+هو|ذكر\s+عنده|اتاه\s+جبريل|في\s+المني|في\s+الرقي|"
    r"اختصما|تخاصما|يقولون|كانا|كانوا|انهما|انهم|سالت|فقلت|اشتري|اتت|اتي|جاءت|جاء|"
    r"رفعت|اصاب|وجدت|اهدت|نذر|وقع\s+في|اغتسلت|اسالك|يزعم|قرا|حدثنا|اخبرنا|انبانا|"
    r"فحدثت|بمثله|مثله|نحوه|بنحوه|يعلموا|تذكر|يكون)\b"
)
BAD_SAHABI_START_RE = re.compile(
    r"^(?:رجلا|امراه|جاريه|اعرابيا|غلاما|صبيا|يهوديا|نصرانيا|شيخا|شابا|عبدا|ناسا|قوما|ملكا|"
    r"الذي|التي|هذا|هذه|ذلك|تلك|ان|في|من|الي|قد|لا|ما|لم|لن|كان|كانت|فحدثت|يكون|تذكر|قراءه)\b"
)
BAD_SAHABI_END_RE = re.compile(
    r"\b(?:قد|في|من|الي|و|بن|ابن|بنت|ابو|ابي|ابا|ام|ذو|ذي|عبد|عن|ان)$"
)

VOCALIZED_TARADDI_RE = re.compile(
    r"\s*ر[\u064B-\u065F]*ض[\u064B-\u065F]*[يى][\u064B-\u065F]*\s+"
    r"ا?ل[\u064B-\u065F]*ل[\u064B-\u065F]*ه[\u064B-\u065F]*\s+"
    r"(?:ت[\u064B-\u065F]*ع[\u064B-\u065F]*ا?ل[\u064B-\u065F]*[يى][\u064B-\u065F]*\s+)?"
    r"ع?[\u064B-\u065F]*ن[\u064B-\u065F]*(?:ه[\u064B-\u065F]*ا|ه[\u064B-\u065F]*م[\u064B-\u065F]*ا|ه[\u064B-\u065F]*م|ه[\u064B-\u065F]*ن|ه[\u064B-\u065F]*)\s*"
)
VOCALIZED_AN_NABI_TAIL_RE = re.compile(
    r"[،,؛\.\s]+(?:ع[\u064B-\u065F]*ن[\u064B-\u065F]*|أ[\u064B-\u065F]*ن[\u064B-\u065F]*)\s+"
    r"(?:ا?ل[\u064B-\u065F]*ن[\u064B-\u065F]*ب[\u064B-\u065F]*ي[\u064B-\u065F]*|"
    r"ر[\u064B-\u065F]*س[\u064B-\u065F]*و?ل[\u064B-\u065F]*\s+ا?ل[\u064B-\u065F]*ل[\u064B-\u065F]*ه[\u064B-\u065F]*).*$"
)

# Known Sahabah / Tabi'in helpers for narration_type (Mawquf vs Marfu)
KNOWN_TABIIN_SPEAKER_RE = re.compile(
    r"^(?:سفيان|ابراهيم|الشعبي|الحسن|عطاء|مجاهد|قتاده|الزهري|ابن سيرين|مسروق|"
    r"علقمه|الاسود|سعيد بن جبير|سعيد بن المسيب|طاوس|مكحول|عمر بن عبد العزيز|"
    r"مالك|الاوزاعي|الشافعي|شريح|ابن شهاب|نافع|عكرمه|القاسم|عروه|سالم|عمرو بن دينار)\b"
)
FAMOUS_SAHABI_IN_MATN_RE = re.compile(
    r"\b(?:عايشه|ابن\s+عباس|ابن\s+مسعود|ابن\s+عمر|ابو\s+هريره|ابا\s+هريره|ابي\s+هريره|"
    r"انس\s+بن\s+مالك|جابر\s+بن\s+عبد\s+الله|ابو\s+سعيد|ابا\s+سعيد|ابي\s+سعيد|"
    r"عمر\s+بن\s+الخطاب|علي\s+بن\s+ابي\s+طالب|عبد\s+الله\s+بن\s+مسعود|عبد\s+الله\s+بن\s+عمرو)\b"
)
MARFU_HUKMAN_RE = re.compile(
    r"(?:نزلت\s+(?:هذه\s+الايه|الايه|فينا|في\s+)|انزلت\s+(?:هذه\s+الايه|في\s+|اخر\s+ما\s+انزل)|"
    r"فنزلت\b|لما\s+نزلت\b|حتي\s+نزلت\b|فينا\s+نزلت\b|انزل\s+هذا\s+في\b|فانزل\s+الله\b|"
    r"اخر\s+(?:ايه|سوره)\s+انزلت|يوم\s+حرمت\s+الخمر|انزل\s+الله\s+الايه|"
    r"كنا\s+(?:نؤمر|ننهي|نقول|نفعل|نصلي|نصوم|نعد|نري|نتوضا|نغتسل|نحج|نعزل|نخرج\s+زكاه|بالمدينه\s+فاذا\s+اذن|يوم\s+الحديبيه)|"
    r"ما\s+كنا\s+ندعو\s+زيد|لم\s+يكن\s+يؤذن|كان\s+اصحاب\s+الشجره|"
    r"وقت\s+لنا|امر\s+بلال|امر\s+الناس\s+ان|امرنا\s+(?:ان|ب)|نهيت\s+ان|نهينا\s+(?:عن|ان)|قد\s+نهي\s+ان|رخص\s+في|"
    r"خليلي\s+اوصاني|الذي\s+انزلت\s+عليه\s+سوره\s+البقره|اتي\s+بابي\s+قحافه|"
    r"من\s+السنه|اراه\s+مرفوعا|رفعه|يرفعه|ورفع\s+الحديث|يبلغ\s+به|^روايه\s+قال\b)"
)

DIAC_CHAR_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u200B-\u200F\uFEFF]")


@dataclass(slots=True)
class _MuslimBlock:
    page_idx: int
    vol: str | None
    page_num: int | None
    chapter_ar: str
    ch_num: str
    marginal_tag: str
    root_nums: list[int]
    is_muqaddimah: bool = False
    lines: list[str] = field(default_factory=list)
    footnotes: list[str] = field(default_factory=list)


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


def _to_unvoc_aligned(text: str) -> str:
    """Diacritic-stripped, Arabic-mapped string with 1-to-1 base-char index alignment to `text`."""
    return strip_diacritics(text).translate(ARABIC_CHAR_MAP)


def _mask_isnad_glosses_aligned(unvoc: str) -> str:
    """Replace parenthetical/dashed isnad glosses with same-length spaces for exact index preservation."""
    chars = list(unvoc)
    for pat in (PAREN_ISNAD_GLOSS_UNVOC_RE, DASH_ISNAD_GLOSS_UNVOC_RE):
        for m in pat.finditer(unvoc):
            for k in range(m.start(), m.end()):
                chars[k] = " "
    return "".join(chars)


def _normalize_isnad_ocr_for_scan(unvoc: str) -> str:
    """Normalize rare OCR typos in isnad verbs/pointers ONLY for detection (not index mapping!)."""
    s = unvoc
    for pat, repl in ISNAD_VERB_OCR_FIXES:
        s = pat.sub(repl, s)
    return s


def _clean_sahabi(name: str) -> str:
    s = clean_raw_markup(name, preserve_newlines=False)
    s = re.sub(r"[\uFD40-\uFDFF]", "", s)
    s = VOCALIZED_TARADDI_RE.sub("", s)
    s = re.sub(r"\([^)]{0,80}\)", "", s)
    s = re.sub(r"\s*[-–—]\s*(?:يعني|وهو|وهي|قال|رجل|رضي)[^-–—]*$", "", s)
    # Strip unbalanced trailing '(' or ')' if any
    s = re.sub(r"\s*\([^)]*$", "", s)
    s = re.sub(r"\s+", " ", s).strip(" ،,:؛.-ـ«»\"'()[]﴿﴾")
    # Strip trailing Zuhri-style narration verbs ('أبا هريرة أخبره', 'عائشة زوج النبي أخبرته', 'جابر يحدث')
    for _ in range(2):
        s_new = TRAILING_NARRATION_VERB_VOC_RE.sub("", s).strip(" ،,:؛.-ـ")
        if s_new == s:
            break
        s = s_new
    s = VOCALIZED_AN_NABI_TAIL_RE.sub("", s).strip(" ،,:؛.-ـ")
    s = re.sub(
        r"\s+(?:ز[\u064B-\u065F]*و[\u064B-\u065F]*ج[\u064B-\u065F]*\s+ا?ل[\u064B-\u065F]*ن[\u064B-\u065F]*ب[\u064B-\u065F]*ي[\u064B-\u065F]*|"
        r"أ[\u064B-\u065F]*م[\u064B-\u065F]*\s+ا?ل[\u064B-\u065F]*م[\u064B-\u065F]*ؤ[\u064B-\u065F]*م[\u064B-\u065F]*ن[\u064B-\u065F]*ي[\u064B-\u065F]*ن[\u064B-\u065F]*|"
        r"ص[\u064B-\u065F]*ا?ح[\u064B-\u065F]*ب[\u064B-\u065F]*\s+ر[\u064B-\u065F]*س[\u064B-\u065F]*و?ل[\u064B-\u065F]*\s+ا?ل[\u064B-\u065F]*ل[\u064B-\u065F]*ه[\u064B-\u065F]*|"
        r"م[\u064B-\u065F]*و[\u064B-\u065F]*ل[\u064B-\u065F]*[ىي]\s+ر[\u064B-\u065F]*س[\u064B-\u065F]*و?ل[\u064B-\u065F]*\s+ا?ل[\u064B-\u065F]*ل[\u064B-\u065F]*ه[\u064B-\u065F]*)\s*$",
        "",
        s,
    ).strip(" ،,:؛.-ـ")
    # Strip leading 'خبر ' (e.g. 'خبر عبد الله بن عمرو')
    s = re.sub(r"^خ[\u064B-\u065F]*ب[\u064B-\u065F]*ر[\u064B-\u065F]*\s+", "", s).strip()
    if "." in s or "؟" in s or "﴿" in s or "!" in s or "(" in s or ")" in s:
        return ""
    if re.match(r"^على\b", strip_diacritics(s)):
        return ""
    if " عن " in strip_diacritics(s):
        parts = re.split(r"\s+ع[\u064B-\u065F]*ن[\u064B-\u065F]*\s+", s)
        tail = parts[-1].strip(" ،,:؛.-ـ")
        tail_norm = normalize_ar(tail)
        if tail and not re.match(r"^(?:ابيه|امه|جده|عمه|خاله|اخيه|اخته|امراته|هذا)\b", tail_norm):
            s = tail
    sn = normalize_ar(s)
    if not sn or len(sn) < 2 or len(sn.split()) > 7:
        return ""
    if (
        NON_SAHABI_WORDS_RE.match(sn)
        or FORBIDDEN_IN_SAHABI_RE.search(sn)
        or BAD_SAHABI_START_RE.match(sn)
        or BAD_SAHABI_END_RE.search(sn)
    ):
        return ""
    return s[:80]


def _strip_leading_taraddi(matn: str) -> str:
    m = matn.lstrip(" ،,:؛.-ـ\n")
    for _ in range(3):
        prev = m
        m = re.sub(r"^[\uFD40-\uFD4F]+[\s،,:؛\.\-]*", "", m)
        m = re.sub(r"^" + VOCALIZED_TARADDI_RE.pattern + r"[،,:؛\.\-]*\s*", "", m)
        m = m.lstrip(" ،,:؛.-ـ\n")
        if m == prev:
            break
    return m


def _separate_trailing_muslim_remark(text: str) -> tuple[str, str]:
    """Separate trailing Imam Muslim / Abu Ishaq / Abu Ahmad remarks after Matn."""
    if not text:
        return "", ""
    unvoc = _to_unvoc_aligned(text)
    for m in TRAILING_MUSLIM_REMARK_RE.finditer(unvoc):
        pos = m.start(1)
        prefix_u = unvoc[:pos]
        if pos < 35:
            continue
        rem_snip = unvoc[pos : pos + 140]
        if rem_snip.startswith("(") and ")" in rem_snip:
            close_rel = rem_snip.index(")")
            inside_paren = rem_snip[1:close_rel].strip()
            after_close = unvoc[pos + close_rel + 1 :].strip()
            # Inline isnad gloss like '(قال مسلم: أبو إسحاق هو السبيعي) عن عطاء...' has actual gloss content inside
            # parens AND continues with an isnad chain after ')'. In contrast, '(قال [أبو الحسين] مسلم)' wraps ONLY
            # the speaker tag inside parens and IS a trailing remark!
            if (
                not re.match(r"^قال\s+(?:ابو\s+الحسين\s+)?مسلم(?:\s+بن\s+الحجاج)?$", inside_paren)
                and len(inside_paren.split()) >= 4
                and len(after_close.split()) >= 6
            ):
                continue
        if len(normalize_ar(prefix_u).split()) < 4:
            continue
        cut_orig = _map_clean_pos_to_orig(text, pos)
        before = text[:cut_orig].rstrip(" \t\n-ـ")
        remark = text[cut_orig:].strip()
        return before, remark
    return text, ""


def _is_pure_ref_only_matn(matn_orig: str, full_block_text: str) -> bool:
    """Return True iff the stripped narration is a pure ref-only secondary chain (or empty stub) with ZERO Ziyadah."""
    if '"' in matn_orig or "«" in matn_orig or "﴿" in matn_orig:
        return False
    m_norm = _normalize_isnad_ocr_for_scan(normalize_ar(matn_orig))
    if not m_norm:
        return True
    if EMPTY_PROPHET_INTRO_STUB_RE.match(m_norm):
        return True
    # Pure isnad-naming variant with NO Matn at all (e.g. p5980 #2327/2 'في رواية فضيل ابن شهاب. وفي رواية جرير محمد الزهري، عن عروة عن عائشة.')
    if (
        '"' not in full_block_text
        and "«" not in full_block_text
        and "﴿" not in full_block_text
        and len(m_norm.split()) <= 50
        and re.search(r"في\s+روايه\s+\S+", m_norm)
        and re.search(r"\bعن\s+\S+(?:\s+\S+){0,2}\s+عن\s+\S+$", m_norm)
        and not re.search(r"\b(?:قال|قالت|رسول\s+الله|النبي)\b", m_norm)
    ):
        return True
    if ZIYADAH_SIGNAL_NORM_RE.search(m_norm):
        return False
    if PURE_REF_MATN_NORM_RE.match(m_norm):
        return True
    if len(m_norm.split()) <= 3 and len(content_tokens(m_norm)) < 2:
        return True

    # Full-block check when chain ends directly with a ref pointer ('بهذا الإسناد / بإسناد فلان / بالإسنادين / مثله / نحوه')
    if '"' not in full_block_text and "«" not in full_block_text and "﴿" not in full_block_text:
        # Use tail after last Tahwil so multi-Tahwil ref-only chains (e.g. p4666 #1829/2) stay short!
        tail_blk = _find_last_tahwil_cut(full_block_text)
        fb_norm = _normalize_isnad_ocr_for_scan(normalize_ar(tail_blk))
        # Pure isnad-naming variant with NO Matn at all (e.g. p5980 #2327/2 'في رواية فضيل ابن شهاب. وفي رواية جرير محمد الزهري، عن عروة عن عائشة.')
        if (
            len(fb_norm.split()) <= 50
            and re.search(r"في\s+روايه\s+\S+", fb_norm)
            and re.search(r"\bعن\s+\S+(?:\s+\S+){0,2}\s+عن\s+\S+$", fb_norm)
            and not re.search(r"\b(?:قال|قالت|رسول\s+الله|النبي)\b", fb_norm)
        ):
            return True
        if not ZIYADAH_SIGNAL_NORM_RE.search(fb_norm) and len(fb_norm.split()) <= 110:
            if re.search(
                r"(?:بهذا\s+الاسناد|باسناده|باسنادهم|في\s+هذا\s+الاسناد|بالاسنادين(?:\s+(?:كليهما|جميعا))?|"
                r"باسناد\s+\S+(?:\s+\S+){0,5}|بهذه\s+القصه|نحو\s+هذه\s+القصه|بهذا\s+الحديث|"
                r"بمثل\s+هذا\s+الحديث|بمثل\s+معني\s+حديث\s+\S+(?:\s+\S+){0,5}|"
                r"بمثل\s+حديث\s+\S+(?:\s+\S+){0,5}|مثل\s+حديث\s+\S+(?:\s+\S+){0,5}|"
                r"نحو\s+حديث\s+\S+(?:\s+\S+){0,5}|بنحو\s+حديث(?:هم|هما|ه|\s+\S+(?:\s+\S+){0,4})|"
                r"بمعني\s+حديث(?:هم|هما|ه|\s+\S+(?:\s+\S+){0,4})|كروايه\s+\S+(?:\s+\S+){0,3}|"
                r"عن\s+(?:النبي\s+صلي\s+الله\s+عليه\s+وسلم|رسول\s+الله\s+صلي\s+الله\s+عليه\s+وسلم|\S+(?:\s+\S+){0,3})\s+"
                r"(?:بمثله|مثله|نحوه|بنحوه|بمعناه|بذلك|بنحو\s+هذا|بمثل\s+هذا)|"
                r"فذكروا\s+الحديث(?:\s+بطوله)?|وذكر\s+الحديث(?:\s+نحوه)?|واقتص\s+الحديث|وساق\s+الحديث|"
                r"املاه\s+علينا\s+املاء|بهذا)"
                r"(?:\s+(?:مثله|بمثله|نحوه|بنحوه|ونحوه|ومثله|بمعناه|معناه|في\s+معناه|بمثل\s+معناه|سواء|الحديث|واسناده|باسناده|بطوله|"
                r"يعني\s+حديث\s+\S+(?:\s+\S+){0,2}|(?:بمثل|مثل|نحو|بنحو|بمعني|بمثل\s+معني)\s+حديث(?:هم|هما|ه|\s+\S+(?:\s+\S+){0,5})|"
                r"كروايه\s+\S+(?:\s+\S+){0,3}|عن\s+\S+(?:\s+\S+){0,3}))*$",
                fb_norm,
            ):
                return True
    return False


def _find_last_tahwil_cut(text: str) -> str:
    """Return slice of `text` starting right after the LAST Tahwil ('ح') preceding the Matn."""
    unvoc = _to_unvoc_aligned(text)
    unvoc_scan = _normalize_isnad_ocr_for_scan(unvoc)
    q_m = re.search(r'["«﴿]', unvoc)
    limit = q_m.start() if q_m and q_m.start() > 25 else min(len(unvoc), 950)
    matches = list(TAHWIL_MUSLIM_RE.finditer(unvoc[:limit]))
    if not matches:
        if unvoc_scan != unvoc:
            matches = list(TAHWIL_MUSLIM_RE.finditer(unvoc_scan[:limit]))
            if not matches:
                return text
        else:
            return text

    for m in reversed(matches):
        cut_pos = _map_clean_pos_to_orig(text, m.start(), include_diac=True)
        cand = text[cut_pos:].lstrip(" \u064B\u064C\u064D\u064E\u064F\u0650\u0651\u0652\u0670،,:؛.-ـ\n")
        cand = re.sub(r"^(?:\(\s*ح\s*\)|ح)[\s\.\،,:؛\-\n]*", "", cand)
        if len(normalize_ar(cand).split()) >= 4:
            return cand
    return text


def _find_matn_newline(w_masked: str) -> int:
    """Return the first newline index in `w_masked` where the following line begins Matn (NOT continued isnad)."""
    pos = 0
    while True:
        nl = w_masked.find("\n", pos)
        if nl == -1:
            return -1
        if nl > 15:
            l1_head = normalize_ar(w_masked[nl + 1 : nl + 80])
            if (
                l1_head
                and not L1_ISNAD_CONT_NORM_RE.match(l1_head)
                and not re.search(r"\b(?:حدثن[اي]|اخبرن[اي]|انبان[اي])\b", l1_head[:55])
            ):
                return nl
        pos = nl + 1


def _is_pure_isnad_prefix(pre_masked: str) -> bool:
    """Guard for CHAIN_POINTER_ZIYADAH_UNVOC_RE: ensure `pre_masked` contains NO Matn quotes/narrative!"""
    if '"' in pre_masked or "«" in pre_masked or "﴿" in pre_masked:
        return False
    # Reject if a substantive non-isnad 'قال: <5+ words>' narrative already began before the pointer!
    if re.search(
        r"(?:قال|قالت)\s*:\s*(?!حدثن|اخبرن|انبان|سمعت|قال\s+)(?:\S+\s+){5,}",
        pre_masked,
    ):
        return False
    # Reject if 'أن رسول الله / أن النبي' already began a substantive clause (>4 words after it before pointer)
    if re.search(
        r"(?:ان|قال)\s+(?:رسول\s+الله|النبي|نبي\s+الله)(?:\s*[\uFDFA\uFD4C])?\s+(?!بمثله|مثله|نحوه|بنحوه|بمعناه|بهذا)(?:\S+\s+){4,}",
        pre_masked,
    ):
        return False
    return True


def _extract_muslim_sahabi_and_matn(
    block_text: str,
    *,
    prev_sahabi: str = "",
    same_root_or_chapter_as_prev: bool = False,
) -> tuple[str, str, bool]:
    """Hybrid isnad stripper tuned specifically for Abd al-Baqi's Sahih Muslim.

    Returns (sahabi_name, matn_original, inherited_from_prev).
    """
    text = block_text.strip()
    if not text:
        return "", "", False

    # Step 0: Strip leading wrapper ('ح ', 'قال مسلم:', 'قال أبو إسحاق:', 'أبو خيثمة زهير بن حرب. حدثنا...')
    unvoc0 = _to_unvoc_aligned(text)
    m_wrap = OPENING_WRAPPER_UNVOC_RE.match(unvoc0)
    if m_wrap:
        cut0 = _map_clean_pos_to_orig(text, m_wrap.end())
        rest0 = text[cut0:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(rest0).split()) >= 3:
            text = rest0

    # Step 1: Handle unchained serial continuations (e.g. Jabir #3007..#3014, Zaynab #1487..#1489, Anas #1428/#2309)
    unvoc1 = _to_unvoc_aligned(text)
    norm1 = normalize_ar(text)
    has_isnad_verb_head = bool(
        ISNAD_START_NORM_RE.match(_normalize_isnad_ocr_for_scan(norm1[:140]))
    )
    if not has_isnad_verb_head:
        m_direct_sp = re.match(
            r"^(?:و|ف)?(?:قال|قالت)\s+([^\n،:؛\.\-«\"﴿]{2,40}?)\s*:\s*(.*)$",
            unvoc1,
            re.DOTALL,
        )
        if m_direct_sp:
            cand_sp = _clean_sahabi(
                text[
                    _map_clean_pos_to_orig(text, m_direct_sp.start(1)) : _map_clean_pos_to_orig(
                        text, m_direct_sp.end(1), include_diac=True
                    )
                ]
            )
            after_colon_orig = text[_map_clean_pos_to_orig(text, m_direct_sp.start(2)) :].lstrip(" ،,:؛.-ـ\n")
            after_norm = normalize_ar(after_colon_orig)
            if cand_sp and not ISNAD_START_NORM_RE.match(after_norm[:80]) and len(after_norm.split()) >= 3:
                return cand_sp, _strip_leading_taraddi(after_colon_orig), False
        if not re.match(r"^(?:و?عن\s+\S+[\s\S]{0,60}?\sعن\s)", norm1[:120]):
            if re.match(
                r"^(?:سرنا\s+مع|ثم\s+مضينا|وشكا\s+الناس|وكان\s+رسول\s+الله|و?قالت\s*:|و?قال\s*:|"
                r"قال\s+ف(?:قلت|دخلت|اتيت|خرجت|حدثت)|فقمت\s+فدخلت|فدخلت)",
                norm1,
            ):
                inh = prev_sahabi if same_root_or_chapter_as_prev and prev_sahabi else ""
                return inh, _strip_leading_taraddi(text), bool(inh)

    # Step 2: Slice after LAST Tahwil ('ح') before the Matn
    working = _find_last_tahwil_cut(text)

    # Step 3: Chain-pointer WITH Ziyadah ('... بهذا الإسناد. وقال: "..."' / '... بإسناد فلان. غير أنه قال: ...')
    w_unvoc = _to_unvoc_aligned(working)
    w_masked = _mask_isnad_glosses_aligned(w_unvoc)
    m_cpz = CHAIN_POINTER_ZIYADAH_UNVOC_RE.match(w_masked)
    if m_cpz and _is_pure_isnad_prefix(m_cpz.group("pre")):
        cut_z = _map_clean_pos_to_orig(working, m_cpz.start("ziy"))
        cand_z = _strip_leading_taraddi(working[cut_z:])
        cand_z_norm = normalize_ar(cand_z)
        if len(cand_z_norm.split()) >= 2 and not ISNAD_LEAK_RE.search(cand_z_norm[:80]):
            prefix_part = working[:cut_z]
            prefix_masked = w_masked[: m_cpz.start("ziy")]
            m_pre_sah = list(
                re.finditer(
                    r"\b(?:عن|ان)\s+([^\n،:؛\.\-\(]{2,42}?)(?=\s*[\.،,:؛]?\s*(?:بهذا|يهذا|بهذ|في\s+هذا|باسناده|باسناد|بالاسنادين|بمثله|مثله|نحوه|بنحوه|بمعناه|بمعني|بمثل|عن\s+النبي|عن\s+رسول))",
                    prefix_masked,
                )
            )
            inh_sah = ""
            if m_pre_sah:
                lm = m_pre_sah[-1]
                cs = _clean_sahabi(
                    prefix_part[
                        _map_clean_pos_to_orig(prefix_part, lm.start(1)) : _map_clean_pos_to_orig(
                            prefix_part, lm.end(1), include_diac=True
                        )
                    ]
                )
                if cs and not KNOWN_TABIIN_SPEAKER_RE.match(normalize_ar(cs)):
                    inh_sah = cs
            inherited = False
            if not inh_sah and same_root_or_chapter_as_prev and prev_sahabi:
                inh_sah = prev_sahabi
                inherited = True
            return inh_sah, cand_z, inherited

    # Step 4: Determine exact Isnad Search Window using Abd al-Baqi's layout anchors (ZERO artificial mid-word slicing!)
    nl_pos = _find_matn_newline(w_masked)
    q_m = re.search(r'["«﴿]', w_masked)
    p_m = PROPHET_ANCHOR_UNVOC_RE.search(w_masked)

    # 4a. Explicit Taraddi marker before Matn quote/prophet
    taraddi_limit = min(
        [x for x in (q_m.start() if q_m else None, (nl_pos + 80) if nl_pos != -1 else None, 650) if x is not None]
    )
    tar_matches = list(
        re.finditer(
            r"(?:^|[\s،,؛\.])(?:و?عن|ان|سمعت|حدثن[اي]|اخبرن[اي]|انه\s+سمع|انها\s+سمعت)\s+"
            r"((?:(?!\s(?:عن|حدثن[اي]|اخبرن[اي])\s)[^\n،:؛\.\-\"«﴿]){2,52}?)"
            r"(?:\s+رض[يى]\s+الله\s+عن(?:ه|ها|هما|هم|هن)|\s*[\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D])",
            w_masked[:taraddi_limit],
        )
    )
    if tar_matches:
        tm = tar_matches[-1]
        sah = _clean_sahabi(
            working[
                _map_clean_pos_to_orig(working, tm.start(1)) : _map_clean_pos_to_orig(
                    working, tm.end(1), include_diac=True
                )
            ]
        )
        cut_t = _map_clean_pos_to_orig(working, tm.end(), include_diac=True)
        cand = _strip_leading_taraddi(working[cut_t:])
        cand_norm = normalize_ar(cand)
        if (
            sah
            and len(cand_norm.split()) >= 2
            and not ISNAD_LEAK_RE.search(cand_norm[:80])
            and not re.match(r"^عن\s+(?!النبي\b|رسول\s+الله\b|نبي\s+الله\b)", cand_norm[:50])
        ):
            return sah, cand, False

    # 4b. Compute tight window strictly BEFORE Prophet anchor / quote / Matn newline (NO '+25' into Matn!)
    win_candidates = [len(w_masked), 750]
    if p_m and p_m.start() > 10:
        win_candidates.append(p_m.start())
    if q_m and q_m.start() > 10:
        win_candidates.append(q_m.start())
    if nl_pos != -1 and nl_pos > 15:
        win_candidates.append(nl_pos + 1)
    win_end = min(win_candidates)

    # Scan on a slightly extended buffer ONLY so the lookahead sees the real word AFTER `win_end`,
    # while requiring `m.end(1) <= win_end` so the Sahabi name NEVER crosses into the Matn AND NEVER slices mid-word!
    scan_buf = w_masked[: min(len(w_masked), win_end + 60)]
    sahabi_pat = re.compile(
        r"(?:^|[\s،,؛\.])(?:انه\s+سمع|انها\s+سمعت|انه\s+راي|انها\s+رات|و?عن|ان|سمعت|حدثن[اي]|اخبرن[اي]|حدثتن[اي]|اخبرتن[اي]|ان\s+[^\s]{2,20}\s+اخبره\s+عن)\s+"
        r"((?:(?!\s(?:عن|حدثن[اي]|اخبرن[اي]|انبان[اي])\s)[^\n،:؛\.\-\"«﴿]){2,55}?)"
        r"(?:\s*[\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D])?"
        r"(?P<glue>\s+(?:اخبر(?:هما|هم|ها|ه)|اخبرت(?:هم|ها|ه)|حدث(?:هما|هم|ها|ه)|حدثت(?:هم|ها|ه)|يحدث|تحدث|يخبر|تخبر))?"
        r"(?=\s*[؛،,\.:]*\s*(?:"
        r"؛|\n|\Z|"
        r"قال\b|قالت\b|قالا\b|يقول\b|تقول\b|"
        r"ان\s+(?:رسول|النبي|نبي|رجلا|امراه|اعرابيا|الله|ابا|عمر|عائشه|عمرا|يهوديا|الناس|قوما|رهطا|وفدا|العباس|فاطمه|زينب|معاذا|بلالا|سعدا|خالد|موسي|ابراهيم|داود|عيسي|ادم|المقداد)|"
        r"انه\s+|انها\s+|انهما\s+|انهم\s+|"
        r"عن\s+(?:رسول\s+الله|النبي|نبي\s+الله)\b|"
        r"سمعت\b|سمع\b|رايت\b|راي\b|سالت\b|سال\b|سئل\b|سئلت\b|يسال\b|كان\b|كانت\b|كنت\b|كنا\b|"
        r"صلي\b|نهي\b|امر\b|اتي\b|اتيت\b|اتت\b|جاء\b|جاءت\b|دخل\b|دخلت\b|خرج\b|خرجت\b|"
        r"خطب\b|شهدت\b|شهد\b|قدم\b|قدمت\b|لما\s+|بينا\s+|بينما\s+|اذا\s+|توضا\b|بعث\b|ارسل\b|"
        r"في\s+قوله\b|روايه\b|ورفع\s+الحديث|يرفعه|رفعه|يبلغ\s+به|"
        r"بمثله|مثله|نحوه|بنحوه|بمعناه|بمعني|بهذا|يهذا|بهذ|باسناده|باسناد|بالاسنادين|[\"«﴿]))"
    )
    s_matches = [m for m in sahabi_pat.finditer(scan_buf) if m.end(1) <= win_end]
    for m in reversed(s_matches):
        raw_name = working[
            _map_clean_pos_to_orig(working, m.start(1)) : _map_clean_pos_to_orig(
                working, m.end(1), include_diac=True
            )
        ]
        sah = _clean_sahabi(raw_name)
        if not sah:
            continue
        # Advance cut_at past any pure-glue narration verb ('أخبره؛', 'حدثه؛', 'يحدث') so Matn starts cleanly!
        end_clean = m.end("glue") if m.group("glue") else m.end(1)
        cut_at = _map_clean_pos_to_orig(working, end_clean, include_diac=True)
        cand = _strip_leading_taraddi(working[cut_at:])
        cand = re.sub(r"^\(\s*(?:يعني|وهو|وهي|واللفظ|اللفظ)[^\)]{1,55}\)\s*[،,:؛\.]?\s*", "", cand)
        cand_norm = normalize_ar(cand)
        if not cand_norm:
            continue
        if ISNAD_LEAK_RE.search(cand_norm[:85]):
            continue
        if re.match(r"^(?:قال|قالت|قالا|قالوا)(?:\s+جميعا)?\s+(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|عن\s)", cand_norm[:60]):
            continue
        if re.match(r"^و?عن\s+(?!النبي\b|رسول\s+الله\b|نبي\s+الله\b)", cand_norm[:50]):
            continue
        if re.match(r"^(?:كلاهما|كلهم|جميعا)\s+عن\b", cand_norm[:40]):
            continue
        if len(cand_norm.split()) >= 2:
            return sah, cand, False

    # Pattern 2: If L0 is pure isnad and L1 starts the Matn, grab the FULL final narrator in L0 (greedy to punctuation!)
    if nl_pos != -1 and nl_pos > 15:
        l0_orig = working[: _map_clean_pos_to_orig(working, nl_pos)]
        l1_rest = _strip_leading_taraddi(working[_map_clean_pos_to_orig(working, nl_pos) + 1 :])
        l1_norm = normalize_ar(l1_rest)
        if (
            l1_norm
            and len(l1_norm.split()) >= 3
            and not ISNAD_LEAK_RE.search(l1_norm[:80])
            and not L1_ISNAD_CONT_NORM_RE.match(l1_norm[:80])
        ):
            l0_masked = w_masked[:nl_pos]
            all_an = list(
                re.finditer(
                    r"(?:^|[\s،,؛\.])(?:و?عن|ان|سمعت|حدثن[اي]|اخبرن[اي])\s+"
                    r"((?:(?!\s(?:عن|حدثن[اي]|اخبرن[اي]|قال|قالت|قالا|يقول|تقول)\b)[^\n،:؛\.\-\"«﴿]){2,52})"
                    r"(?=[،,؛\.\n]|\s+(?:قال|قالت|قالا|يقول|تقول|ان\s+|انه\s+|انها\s+|عن\s+)|\Z)",
                    l0_masked,
                )
            )
            for am in reversed(all_an):
                cs = _clean_sahabi(
                    l0_orig[
                        _map_clean_pos_to_orig(l0_orig, am.start(1)) : _map_clean_pos_to_orig(
                            l0_orig, am.end(1), include_diac=True
                        )
                    ]
                )
                if cs:
                    cut_l0 = _map_clean_pos_to_orig(l0_orig, am.end(1), include_diac=True)
                    tail_l0 = _strip_leading_taraddi(l0_orig[cut_l0:])
                    combined = f"{tail_l0}\n{l1_rest}".strip() if tail_l0 else l1_rest
                    comb_norm = normalize_ar(combined)
                    if (
                        not ISNAD_LEAK_RE.search(comb_norm[:80])
                        and not re.match(r"^و?عن\s+(?!النبي\b|رسول\s+الله\b|نبي\s+الله\b)", comb_norm[:50])
                        and not re.match(r"^(?:كلاهما|كلهم|جميعا)\s+عن\b", comb_norm[:40])
                    ):
                        return cs, combined, False

    # Pattern 3: Fallback to Prophet anchor directly if isnad still present (only when Matn after Prophet has >= 3 words)
    if p_m and p_m.start() > 10:
        cut_p = _map_clean_pos_to_orig(working, p_m.start())
        cand_p = _strip_leading_taraddi(working[cut_p:])
        cand_p_norm = normalize_ar(cand_p)
        if (
            len(cand_p_norm.split()) >= 3
            and not EMPTY_PROPHET_INTRO_STUB_RE.match(cand_p_norm)
            and not ISNAD_LEAK_RE.search(cand_p_norm[:80])
        ):
            before_p = w_masked[: p_m.start()]
            sah_p = ""
            for buf_scan in (before_p, w_unvoc[: p_m.start()]):
                an_last = list(
                    re.finditer(
                        r"(?:^|[\s،,؛\.])(?:و?عن|ان|سمعت|حدثن[اي]|اخبرن[اي])\s+"
                        r"((?:(?!\s(?:عن|حدثن[اي]|اخبرن[اي]|قال|قالت|يقول)\b)[^\n،:؛\.\-\"«﴿]){2,48})"
                        r"(?=[،,؛\.\n\)]|\s+(?:قال|قالت|قالا|يقول|ان\s+|انه\s+|عن\s+)|\Z)",
                        buf_scan,
                    )
                )
                for am in reversed(an_last):
                    cs = _clean_sahabi(
                        working[
                            _map_clean_pos_to_orig(working, am.start(1)) : _map_clean_pos_to_orig(
                                working, am.end(1), include_diac=True
                            )
                        ]
                    )
                    if cs:
                        sah_p = cs
                        break
                if sah_p:
                    break
            if not sah_p and same_root_or_chapter_as_prev and prev_sahabi:
                return prev_sahabi, cand_p, True
            return sah_p, cand_p, False

    # Pattern 4: Common Arabic fallback
    fb_sah, fb_matn = extract_sahabi_and_matn(working, raw_html=None)
    fb_sah_clean = _clean_sahabi(fb_sah) if fb_sah else ""
    if not fb_sah_clean and same_root_or_chapter_as_prev and prev_sahabi:
        return prev_sahabi, _strip_leading_taraddi(fb_matn), True
    return fb_sah_clean, _strip_leading_taraddi(fb_matn), False


def _classify_muslim_narration_type(
    *,
    matn_orig: str,
    sahabi_name: str,
    raw_block: str,
    is_muallaq: bool,
    inherited_marfu: bool,
) -> NarrationType:
    if is_muallaq:
        return "muallaq"
    no_q = QURAN_PLACEHOLDER_RE.sub(" __QURAN__ ", matn_orig)
    u_qudsi = strip_diacritics(expand_islamic_ligatures(no_q)).translate(ARABIC_CHAR_MAP)
    if QUDSI_UNVOC_RE.search(u_qudsi):
        return "qudsi"
    matn_norm = normalize_ar(matn_orig)
    if PROPHET_ANCHOR_NORM_RE.search(matn_norm) or inherited_marfu:
        return "marfu"
    if MARFU_HUKMAN_RE.search(matn_norm):
        return "marfu"
    raw_norm = normalize_ar(raw_block)
    if PROPHET_ANCHOR_NORM_RE.search(raw_norm):
        return "marfu"
    # Rare pure Mawquf / Maqtu' in Sahih Muslim (never mark as maqtu if Matn reports a famous Sahabi's speech!)
    sah_norm = normalize_ar(sahabi_name)
    if (
        sah_norm
        and KNOWN_TABIIN_SPEAKER_RE.match(sah_norm)
        and not FAMOUS_SAHABI_IN_MATN_RE.search(matn_norm[:180])
    ):
        return "maqtu"
    return "mawquf"


@register_parser
class MuslimParser(BaseBookParser):
    """Dedicated isolated Stage A parser for Sahih Muslim (1727 — Abd al-Baqi)."""

    book_id = 1727

    @property
    def expected_hadith_count(self) -> int:
        # Total narrated chains across Abd al-Baqi's Sahih Muslim
        # (7 Muqaddimah roots + 7,389 main headers + 46 'م (N)' headers + 17 unnumbered mid-page chains = 7,459)
        return 7459

    def _build_meta_heading_level_map(self) -> dict[tuple[int, str], int]:
        out: dict[tuple[int, str], int] = {}
        for h in self.indexes.get("headings", []):
            p = int(h["page"])
            lvl = int(h.get("level") or 2)
            t = normalize_ar(str(h.get("title") or ""))
            if t:
                out[(p, t)] = lvl
        return out

    def _parse_header_line(
        self,
        ln: str,
        *,
        page_idx: int,
        prev_root: int | None,
    ) -> tuple[str, str, list[int], str] | None:
        m = MUSLIM_HEADER_RE.match(ln)
        if not m:
            return None
        rest = (m.group("rest") or "").strip()
        if re.match(r"^(?:باب|بَاب|كتاب|كِتَاب|أبواب|أَبْوَاب)\b", rest):
            return None

        ch_raw = (m.group("ch") or m.group("ch_only") or "").translate(ARABIC_CHAR_MAP)
        ch_clean = re.sub(r"\s+", "", ch_raw)
        m_tag = (
            m.group("m1") or m.group("m1_after") or m.group("m2") or m.group("m_in") or m.group("m3") or ""
        ).strip()
        rt_raw = m.group("rt1") or m.group("rt2") or m.group("rt3") or m.group("rt_ocr_open") or ""
        rt_ascii = rt_raw.translate(ARABIC_CHAR_MAP).strip()

        if rt_ascii.startswith("0") and len(rt_ascii) >= 2:
            rt_ascii = rt_ascii[1:]

        rints: list[int] = []
        for part in rt_ascii.split("/"):
            part = part.strip()
            if part.isdigit():
                val = int(part)
                if val > 3033 and "٩" in ln[:26] and ")" not in ln[:26]:
                    val = int(str(val)[:-1])
                rints.append(val)

        if not rints:
            fixed = VERIFIED_ROOT_OCR_FIXES.get((page_idx, None))
            if fixed is not None:
                rints = [fixed]
            elif prev_root is not None:
                rints = [prev_root]
        else:
            fixed = VERIFIED_ROOT_OCR_FIXES.get((page_idx, rints[0]))
            if fixed is not None:
                rints[0] = fixed

        return ch_clean, m_tag, rints, rest

    def _should_split_midpage_chain(self, current_block: _MuslimBlock | None, ln: str) -> bool:
        """Detect unnumbered follow-up chain ('وحَدَّثَنَا / وحَدَّثَنِيهِ') placed on a new line AFTER a completed Matn."""
        if current_block is None or not current_block.lines:
            return False
        if not MIDPAGE_SECOND_CHAIN_START_RE.match(ln):
            return False
        prev_ln = current_block.lines[-1].strip()
        if not prev_ln:
            return False
        # Must end a completed sentence (NOT ':', '،', '؛', or Tahwil 'ح')
        if not re.search(r'[\.\?\؟!\"»\)]$', prev_ln) or re.search(r"(?:^|\s)ح\.$", prev_ln):
            return False
        # Reject if the previous line itself is pure isnad (e.g. p3745 'ح وحدثناه... حدثنا عبد الصمد.')
        prev_norm = normalize_ar(prev_ln[-85:])
        if ISNAD_LEAK_RE.search(prev_norm) and '"' not in prev_ln and "«" not in prev_ln:
            return False
        acc = " ".join(current_block.lines)
        if not (
            '"' in acc
            or "«" in acc
            or "ﷺ" in acc
            or re.search(r"(?:نحو\s+حديث|بمثل\s+حديث|بمثله|مثله|نحوه)\s*$", prev_norm)
        ):
            return False
        return True

    def parse(self) -> list[RawExtractedItem]:
        meta_lvl_map = self._build_meta_heading_level_map()
        heading_stack: list[tuple[int, str]] = []

        def _update_stack(level: int, title_raw: str) -> None:
            t_clean = clean_raw_markup(title_raw, preserve_newlines=False)
            if not t_clean:
                return
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, t_clean))

        def _current_chapter(fallback_page: int) -> str:
            if heading_stack:
                return " > ".join(t for _, t in heading_stack)
            return self.heading_tracker.path_for_page(fallback_page)

        blocks: list[_MuslimBlock] = []
        current_block: _MuslimBlock | None = None
        last_root: int | None = None

        for idx0, pg in enumerate(self.pages):
            idx1 = idx0 + 1
            vol_val = pg.get("vol")
            vol = str(vol_val) if vol_val is not None else None
            page_raw = pg.get("page")
            page_num = (
                int(str(page_raw).translate(ARABIC_CHAR_MAP))
                if page_raw is not None and str(page_raw).translate(ARABIC_CHAR_MAP).isdigit()
                else None
            )
            raw_text = html.unescape(str(pg.get("text") or ""))

            # Split off '_________' (p3..p10) and '<hr>' (3,023 Abd al-Baqi/Nawawi commentary footnotes!)
            body_no_us = UNDERSCORE_SEP_RE.split(raw_text, maxsplit=1)[0]
            hr_parts = HR_SPLIT_RE.split(body_no_us, maxsplit=1)
            body_html = hr_parts[0]
            fn_text = clean_raw_markup(hr_parts[1], preserve_newlines=False) if len(hr_parts) > 1 else ""

            # Keep heading stack synchronized across ALL pages
            for sm in TITLE_SPAN_FULL_RE.finditer(body_html):
                attrs, inner = sm.group(1), sm.group(2)
                m_lvl = DATA_LEVEL_RE.search(attrs)
                if m_lvl:
                    lvl = int(m_lvl.group(1))
                else:
                    lvl = meta_lvl_map.get((idx1, normalize_ar(inner)), 2)
                _update_stack(lvl, inner)

            is_muq = idx1 in MUQADDIMAH_NUMBERED_PAGES
            if idx1 < 62 and not is_muq:
                current_block = None
                continue

            body_work = TITLE_SPAN_FULL_RE.sub("\n", body_html)
            # Preserve newline before a new header after '⦗N⦘', otherwise collapse '⦗N⦘' into a single space!
            body_work = INLINE_PAGE_NUM_BEFORE_HDR_RE.sub("\n", body_work)
            body_work = INLINE_PAGE_NUM_COLLAPSE_RE.sub(" ", body_work)
            body_work = INLINE_MARGINAL_SPLIT_RE.sub(r"\1\n\2", body_work)

            raw_lines = [ln.strip() for ln in body_work.splitlines() if ln.strip()]
            lines: list[str] = []
            for ln in raw_lines:
                if ln in (".", "،", "؛", "-") or BISMILLAH_ONLY_RE.match(ln):
                    continue
                lines.append(ln)

            if not lines:
                continue

            ch_ar = _current_chapter(idx1)
            page_had_header = False

            for li, ln in enumerate(lines):
                parsed = self._parse_header_line(ln, page_idx=idx1, prev_root=last_root)
                if parsed is not None:
                    ch_clean, m_tag, rints, rest = parsed
                    page_had_header = True
                    blk = _MuslimBlock(
                        page_idx=idx1,
                        vol=vol,
                        page_num=page_num,
                        chapter_ar=ch_ar,
                        ch_num=ch_clean,
                        marginal_tag=m_tag,
                        root_nums=rints,
                        is_muqaddimah=is_muq,
                        lines=[rest] if rest else [],
                        footnotes=[fn_text] if fn_text else [],
                    )
                    blocks.append(blk)
                    current_block = blk
                    if rints:
                        last_root = rints[0]
                    continue

                if li == 0 and not page_had_header:
                    if UNNUMBERED_ISNAD_PAGE_START_RE.match(ln) and last_root is not None:
                        blk = _MuslimBlock(
                            page_idx=idx1,
                            vol=vol,
                            page_num=page_num,
                            chapter_ar=ch_ar,
                            ch_num="",
                            marginal_tag="unnumbered",
                            root_nums=[last_root],
                            is_muqaddimah=is_muq,
                            lines=[ln],
                            footnotes=[fn_text] if fn_text else [],
                        )
                        blocks.append(blk)
                        current_block = blk
                        page_had_header = True
                        continue
                    if current_block is not None:
                        current_block.lines.append(ln)
                        if fn_text and fn_text not in current_block.footnotes:
                            current_block.footnotes.append(fn_text)
                else:
                    # Check mid-page unnumbered secondary chain after a completed Matn (17 confirmed pages!)
                    if self._should_split_midpage_chain(current_block, ln) and last_root is not None:
                        blk = _MuslimBlock(
                            page_idx=idx1,
                            vol=vol,
                            page_num=page_num,
                            chapter_ar=ch_ar,
                            ch_num="",
                            marginal_tag="unnumbered_inline",
                            root_nums=[last_root],
                            is_muqaddimah=is_muq,
                            lines=[ln],
                            footnotes=[fn_text] if fn_text else [],
                        )
                        blocks.append(blk)
                        current_block = blk
                    elif current_block is not None:
                        current_block.lines.append(ln)

        # Pass 2: Convert all assembled blocks into clean RawExtractedItem records
        # Supports BOTH backward- and forward-referencing ref-only chains (e.g. p4461 #1731, p4506 #1751)
        items: list[RawExtractedItem] = []
        root_seq_counter: dict[str, int] = {}
        last_item_by_root: dict[int, RawExtractedItem] = {}
        pending_forward_refs: dict[int, list[dict[str, Any]]] = {}
        last_item_any: RawExtractedItem | None = None

        for blk in blocks:
            raw_joined = "\n".join(blk.lines).strip()
            if not raw_joined:
                continue

            if len(blk.root_nums) >= 2:
                lo, hi = min(blk.root_nums), max(blk.root_nums)
                root_key = f"{lo}-{hi}" if lo != hi else str(lo)
                primary_root = lo
            elif blk.root_nums:
                root_key = str(blk.root_nums[0])
                primary_root = blk.root_nums[0]
            else:
                root_key = blk.ch_num or "0"
                primary_root = None

            is_muallaq = bool(MUSLIM_MUALLAQ_OPEN_RE.match(_to_unvoc_aligned(raw_joined)[:90]))
            body_no_rem, trailing_remark = _separate_trailing_muslim_remark(raw_joined)

            parent_item: RawExtractedItem | None = None
            if primary_root is not None and primary_root in last_item_by_root:
                parent_item = last_item_by_root[primary_root]
            elif last_item_any is not None and last_item_any.chapter_ar == blk.chapter_ar:
                parent_item = last_item_any

            prev_sah = parent_item.sahabi_name if parent_item is not None else ""
            same_ctx = parent_item is not None
            prev_was_marfu = bool(
                parent_item is not None and parent_item.narration_type in {"marfu", "qudsi"}
            )

            sahabi_name, matn_original, inherited_chain = _extract_muslim_sahabi_and_matn(
                body_no_rem,
                prev_sahabi=prev_sah,
                same_root_or_chapter_as_prev=same_ctx,
            )

            # Check pure ref-only secondary chain or empty-Matn stub -> pre-fold!
            if _is_pure_ref_only_matn(matn_original, body_no_rem):
                # Prefer same-root preceding parent; else queue as forward-ref for same root; else fallback to chapter parent
                if primary_root is not None and primary_root in last_item_by_root:
                    seq = root_seq_counter.get(root_key, 0) + 1
                    root_seq_counter[root_key] = seq
                    ref_hnum = root_key if seq == 1 else f"{root_key}/{seq}"
                    cit: dict[str, Any] = {
                        "vol": blk.vol,
                        "page_num": blk.page_num,
                        "hadith_num": ref_hnum,
                        "ch_num": blk.ch_num,
                        "chapter_ar": blk.chapter_ar,
                        "grade_tier": "sahih",
                        "narration_type": "mutabaah_pointer",
                        "reason": "ref_only_stub",
                    }
                    if trailing_remark:
                        cit["muslim_remark"] = trailing_remark[:220]
                    last_item_by_root[primary_root].internal_takhrij.append(cit)
                    continue
                if primary_root is not None:
                    # Forward-referencing chain (e.g. p4461 #1731, p4506 #1751) — attach when substantive root item arrives!
                    cit_fwd: dict[str, Any] = {
                        "vol": blk.vol,
                        "page_num": blk.page_num,
                        "hadith_num": f"{root_key}/pre",
                        "ch_num": blk.ch_num,
                        "chapter_ar": blk.chapter_ar,
                        "grade_tier": "sahih",
                        "narration_type": "mutabaah_pointer",
                        "reason": "ref_only_stub",
                    }
                    if trailing_remark:
                        cit_fwd["muslim_remark"] = trailing_remark[:220]
                    pending_forward_refs.setdefault(primary_root, []).append(cit_fwd)
                    continue
                if parent_item is not None:
                    seq = root_seq_counter.get(root_key, 0) + 1
                    root_seq_counter[root_key] = seq
                    ref_hnum = root_key if seq == 1 else f"{root_key}/{seq}"
                    parent_item.internal_takhrij.append(
                        {
                            "vol": blk.vol,
                            "page_num": blk.page_num,
                            "hadith_num": ref_hnum,
                            "ch_num": blk.ch_num,
                            "chapter_ar": blk.chapter_ar,
                            "grade_tier": "sahih",
                            "narration_type": "mutabaah_pointer",
                            "reason": "ref_only_stub",
                        }
                    )
                    continue

            seq = root_seq_counter.get(root_key, 0) + 1
            root_seq_counter[root_key] = seq
            hadith_num_str = root_key if seq == 1 else f"{root_key}/{seq}"

            narration_type = _classify_muslim_narration_type(
                matn_orig=matn_original,
                sahabi_name=sahabi_name,
                raw_block=body_no_rem,
                is_muallaq=is_muallaq,
                inherited_marfu=(
                    (inherited_chain or (primary_root is not None and primary_root in last_item_by_root))
                    and prev_was_marfu
                ),
            )

            if blk.is_muqaddimah:
                auth_by = "مسلم (المقدمة)"
                base_note = "صحيح (مقدمة صحيح مسلم)"
            elif narration_type == "muallaq":
                auth_by = "مسلم"
                base_note = "معلّق في صحيح مسلم"
            elif narration_type == "qudsi":
                auth_by = "مسلم"
                base_note = "حديث قدسي (صحيح مسلم)"
            else:
                auth_by = "مسلم"
                base_note = "صحيح (صحيح مسلم)"

            if trailing_remark:
                grade_note = f"{base_note} | تعليق: {trailing_remark[:260]}"
            else:
                grade_note = base_note

            fn_parts = [p for p in [trailing_remark, *blk.footnotes] if p]
            combined_fn = " | ".join(fn_parts)

            item = self.make_item(
                hadith_num=hadith_num_str,
                vol=blk.vol,
                page_num=blk.page_num,
                chapter_ar=blk.chapter_ar,
                sahabi_name=sahabi_name,
                matn_original=matn_original,
                grade_tier="sahih",
                grade_authenticated_by=auth_by,
                grade_note_ar=grade_note,
                narration_type=narration_type,
                raw_footnote=combined_fn,
            )

            # Attach any queued forward-referencing ref-only chains for this root!
            for rn in blk.root_nums:
                fwd_list = pending_forward_refs.pop(rn, None)
                if fwd_list:
                    for idx_f, fcit in enumerate(fwd_list, 1):
                        fcit["hadith_num"] = f"{rn}/pre{idx_f}"
                        item.internal_takhrij.append(fcit)

            items.append(item)
            last_item_any = item
            for rn in blk.root_nums:
                last_item_by_root[rn] = item

        # Safety flush: if any pending_forward_refs never got a substantive same-root item (e.g. a cross-ref-only root),
        # attach them to the last item of that chapter/previous item so ZERO chains are ever silently lost!
        if pending_forward_refs and items:
            by_ch: dict[str, RawExtractedItem] = {}
            for it in items:
                by_ch.setdefault(it.chapter_ar, it)
            for rn, fwd_list in pending_forward_refs.items():
                for fcit in fwd_list:
                    fcit["hadith_num"] = str(rn)
                    target = by_ch.get(fcit["chapter_ar"], items[-1])
                    target.internal_takhrij.append(fcit)

        return items


if __name__ == "__main__":
    from scripts.pipeline.book_gate_runner import run_book_gate

    passed, _ = run_book_gate(1727)
    raise SystemExit(0 if passed else 2)
