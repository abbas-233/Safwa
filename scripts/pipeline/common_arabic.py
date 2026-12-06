from __future__ import annotations

import hashlib
import html
import re

from scripts.pipeline.common_models import GradeTier

# Arabic diacritics, Quranic annotation marks, tatweel, and zero-width marks
DIACRITICS_RE = re.compile(
    r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u200B-\u200F\uFEFF]"
)
PUNCT_RE = re.compile(r"[^\w\s\u0621-\u064A0-9]", re.UNICODE)
WHITESPACE_RE = re.compile(r"\s+")
HORIZ_SPACE_RE = re.compile(r"[ \t\u00A0]+")

# Markup & printed page-number markers found in turath.io books
INLINE_PAGE_MARKER_RE = re.compile(r"⦗[^⦘]*⦘")
BLOCK_HTML_TAG_RE = re.compile(r"</?(?:p|div|br|hr|li|tr|td|th|h[1-6])[^>]*>", re.IGNORECASE)
SPAN_HTML_TAG_RE = re.compile(r"</?(?:span|s\d+)[^>]*>", re.IGNORECASE)
ANY_HTML_TAG_RE = re.compile(r"<[^>]+>")

# Islamic Unicode presentation ligatures (22,672+ occurrences across the 14 books!)
LIGATURE_MAP: dict[str, str] = {
    "\uFD40": " رحمه الله ",          # ﵀
    "\uFD41": " رضي الله عنه ",       # ﵁
    "\uFD42": " رضي الله عنها ",      # ﵂
    "\uFD43": " رضي الله عنهم ",      # ﵃
    "\uFD44": " رضي الله عنهما ",     # ﵄
    "\uFD45": " رضي الله عنهن ",      # ﵅
    "\uFD46": " صلى الله عليه وآله ", # ﵆
    "\uFD47": " عليه السلام ",        # ﵇
    "\uFD48": " عليهما السلام ",      # ﵈
    "\uFD49": " عليهم السلام ",       # ﵉
    "\uFD4A": " عليه الصلاة والسلام ",# ﵊
    "\uFD4B": " قدس سره ",            # ﵋
    "\uFD4C": " صلى الله عليه وسلم ", # ﵌
    "\uFD4D": " رضي الله عنه ",       # ﵍
    "\uFD4E": " تبارك وتعالى ",       # ﵎
    "\uFD4F": " رحمهم الله ",         # ﵏
    "\uFDFA": " صلى الله عليه وسلم ", # ﷺ
    "\uFDFB": " جل جلاله ",           # ﷻ
    "\uFDFE": " سبحانه وتعالى ",      # ﷾
    "\uFDFF": " عز وجل ",             # ﷿
}
LIGATURE_RE = re.compile("[" + "".join(LIGATURE_MAP.keys()) + "]")

ARABIC_CHAR_MAP = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ى": "ي",
        "ة": "ه",
        "ؤ": "و",
        "ئ": "ي",
        "٠": "0",
        "١": "1",
        "٢": "2",
        "٣": "3",
        "٤": "4",
        "٥": "5",
        "٦": "6",
        "٧": "7",
        "٨": "8",
        "٩": "9",
    }
)

HASH_NOISE_RE = re.compile(
    r"\b(?:صلي الله عليه وسلم|صلي الله عليه واله|عليه السلام|عليهما السلام|عليهم السلام|"
    r"عليه الصلاه والسلام|رضي الله عنه|رضي الله عنها|رضي الله عنهما|رضي الله عنهم|رضي الله عنهن|"
    r"رحمه الله|رحمهم الله|عز وجل|تبارك وتعالي|سبحانه وتعالي|جل جلاله|تعالي|قال|فقال|انه|ان)\b"
)

ISNAD_PREFIX_RE = re.compile(
    r"^(?:\s*(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|انباني|نا|ثنا|ارنا|"
    r"وحدثنا|وحدثني|واخبرنا|واخبرني|قال حدثنا|قال اخبرنا|سمعت)\b)"
)

# Strict isnad-leak detector for Gate 3: excludes prophetic matn openings like
# 'حدثنا رسول الله ﷺ' or 'سمعت النبي ﷺ' or 'أخبرني ...' inside direct speech quotes.
ISNAD_LEAK_RE = re.compile(
    r"^(?:\s*(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|انباني|نا|ثنا|ارنا|"
    r"وحدثنا|وحدثني|واخبرنا|واخبرني|قال حدثنا|قال اخبرنا)\s+"
    r"(?!رسول\s+الله\b|النبي\b))"
)

# Matches both spelled-out Taraddi AND Unicode Taraddi ligatures (\uFD41-\uFD45, \uFD4D)
# while keeping 1-to-1 character alignment with original vocalized text!
TARADDI_RE = re.compile(
    r"(?:عن|ان|سمعت)\s+([^\n،:؛\-]{2,55}?)"
    r"(?:\s+رض[يى]\s+الله\s+عن(?:ه|ها|هما|هم|هن)|\s*[\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D])"
)

# Tahwil (تحويل الإسناد: ح / (ح) followed by وحدثنا / حدثنا / وأخبرنا / وأنبأنا / ثنا / نا)
TAHWIL_RE = re.compile(
    r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)(?:[\s،.:؛\-]+(?:و?(?:حدثن[اي]|اخبرن[اي]|انبان[اي]|ثنا|نا|قال\s+حدثن[اي]|قال\s+اخبرن[اي]|قال\s+وحدثن[اي])))\b"
)

PROPHET_ANCHOR_RE = re.compile(
    r"(?:ان|عن)\s+(?:رسول الله|النبي)\b|"
    r"(?:قال|سمعت|رايت|سالت|كان|نهي|امر|صلي|خطب|قضي|بعث)\s+(?:رسول الله|النبي)\b|"
    r"رسول الله\s*[\uFDFA\uFD4C]|النبي\s*[\uFDFA\uFD4C]"
)

LAST_AN_BEFORE_QALA_RE = re.compile(
    r"(?:^|\s)عن\s+([^\n،:؛\-]{2,45}?)\s*(?:،\s*)?\b(?:قال|قالت|يقول|تقول|ان|انه|انها|سمع|راي)\b"
)

# HTML-assisted extraction patterns (used for Bukhari 1681 & Nasa'i 829)
MAN_ANCHOR_RE = re.compile(r'<a\s+href="inr://man-\d+"[^>]*>(.*?)</a>', re.DOTALL | re.IGNORECASE)
HADEETH_TAG_RE = re.compile(r"<hadeeth-\d+>", re.IGNORECASE)

# Conservative grading regexes (Phase 2C & Phase 3)
CONSENSUS_WEAK_RE = re.compile(
    r"\b(?:موضوع|باطل|كذب|لا اصل له|ضعيف جدا|واه|واهي|منكر جدا|متروك|ساقط|تالف|شبه موضوع|منكر الاسناد)\b"
)
OPENING_WEAK_RE = re.compile(
    r"^(?:\s*(?:اسناده ضعيف|حديث ضعيف|ضعيف الاسناد|ضعيف جدا|ضعيف|منقطع|مرسل|معضل|موضوع|باطل|منكر|واه|ساقط|تالف|اسناده واه|اسناده منقطع|اسناده مرسل)\b)"
)
AUTH_RE = re.compile(
    r"(?:اسناده صحيح|حديث صحيح|صحيح لغيره|صحيح بشواهده|صحيح بطرقه|صح من وجه اخر|"
    r"رجاله رجال الصحيح|رجاله ثقات|علي شرط الشيخين|علي شرط البخاري|علي شرط مسلم|"
    r"صحيح الاسناد|اسناده حسن|حديث حسن|حسن لغيره|حسن بشواهده|حسن صحيح|اسناده قوي|اسناده جيد|"
    r"اسناده لا باس به|صالح للاحتجاج|متفق عليه|اخرجه البخاري|اخرجه مسلم)"
)
SAHIH_SPECIFIC_RE = re.compile(
    r"(?:اسناده صحيح|حديث صحيح|صحيح لغيره|صحيح بشواهده|صحيح الاسناد|رجاله رجال الصحيح|"
    r"علي شرط الشيخين|علي شرط البخاري|علي شرط مسلم|متفق عليه|صحيح\s*[-–:])"
)
HASAN_SPECIFIC_RE = re.compile(
    r"(?:اسناده حسن|حديث حسن|حسن لغيره|حسن بشواهده|حسن صحيح|اسناده قوي|اسناده جيد|"
    r"رجاله ثقات|اسناده لا باس به|حسن\s*[-–:])"
)
WEAK_RE = re.compile(
    r"(?:اسناده ضعيف|حديث ضعيف|ضعيف الاسناد|فيه ضعف|منقطع|مرسل|معضل|فيه لين|"
    r"ضعفه|مجهول|مدلس|فيه فلان وهو ضعيف|لا يصح|لم يصح|موضوع|منكر|واه|متروك|كذاب|ساقط)"
)


def strip_diacritics(text: str) -> str:
    """Remove Arabic diacritics, tatweel, and invisible marks without altering base letters."""
    return DIACRITICS_RE.sub("", text) if text else ""


def expand_islamic_ligatures(text: str) -> str:
    """Expand Arabic presentation ligatures (﵁, ﵄, ﷺ, ﷿, etc.) into full Arabic phrases."""
    if not text:
        return ""
    return LIGATURE_RE.sub(lambda m: LIGATURE_MAP[m.group(0)], text)


def clean_raw_markup(text: str, *, preserve_newlines: bool = True) -> str:
    """Strip HTML tags, entities (&quot;), and inline page markers ⦗123⦘ cleanly."""
    if not text:
        return ""
    cleaned = html.unescape(text)
    cleaned = INLINE_PAGE_MARKER_RE.sub(" ", cleaned)
    cleaned = BLOCK_HTML_TAG_RE.sub("\n" if preserve_newlines else " ", cleaned)
    cleaned = SPAN_HTML_TAG_RE.sub(" ", cleaned)
    cleaned = ANY_HTML_TAG_RE.sub("", cleaned)
    if preserve_newlines:
        lines = [HORIZ_SPACE_RE.sub(" ", line).strip() for line in cleaned.splitlines()]
        return "\n".join(line for line in lines if line).strip()
    return WHITESPACE_RE.sub(" ", cleaned).strip()


def normalize_ar(text: str, *, for_hash: bool = False) -> str:
    """Normalize Arabic text for FTS5 indexing or Matn deduplication hashing."""
    if not text:
        return ""
    cleaned = clean_raw_markup(text, preserve_newlines=False)
    cleaned = expand_islamic_ligatures(cleaned)
    cleaned = DIACRITICS_RE.sub("", cleaned).translate(ARABIC_CHAR_MAP)
    cleaned = PUNCT_RE.sub(" ", cleaned)
    if for_hash:
        cleaned = HASH_NOISE_RE.sub(" ", cleaned)
    return WHITESPACE_RE.sub(" ", cleaned).strip()


def compute_matn_hash(matn_clean: str) -> str:
    """Deterministic SHA-1 digest of boilerplate-stripped normalized Matn."""
    canonical = normalize_ar(matn_clean, for_hash=True)
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()


def _clean_speaker_name(raw_name: str) -> str:
    name = clean_raw_markup(raw_name, preserve_newlines=False)
    name = LIGATURE_RE.sub("", name)
    name = WHITESPACE_RE.sub(" ", name).strip(" ،,:؛.-ـ«»\"'()[]")
    return name[:80]


def _map_clean_pos_to_orig(
    orig: str, target_clean_idx: int, *, include_trailing_diacritics: bool = False
) -> int:
    """Map an index in diacritic-stripped text back to its exact index in vocalized text."""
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


def _extract_via_html_tags(raw_html: str) -> tuple[str, str] | None:
    """Leverage <a href='inr://man-...'> and <hadeeth-N> tags (Bukhari 1681 & Nasa'i 829)."""
    h_match = HADEETH_TAG_RE.search(raw_html)
    if not h_match:
        return None
    before_hadeeth = raw_html[: h_match.start()]
    man_matches = list(MAN_ANCHOR_RE.finditer(before_hadeeth))
    if not man_matches:
        return None

    last_man = man_matches[-1]
    sahabi = _clean_speaker_name(last_man.group(1))
    # Preserve prophetic attribution between last narrator tag and <hadeeth-N>
    # (e.g., '﵄ قَالَ: قَالَ رَسُولُ اللَّهِ ﷺ: «...»'), stripping only leading taraddi/punctuation.
    after_man_html = raw_html[last_man.end() :]
    after_man_clean = clean_raw_markup(after_man_html, preserve_newlines=True)
    # Remove leading punctuation + Taraddi ligature/vocalized phrase attached to the Sahabi name
    after_man_clean = after_man_clean.lstrip(" ،,:؛.-ـ")
    after_man_clean = re.sub(
        r"^(?:[\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D]|"
        r"ر[\u064B-\u065F]*ض[\u064B-\u065F]*[يى][\u064B-\u065F]*\s+"
        r"ا?ل[\u064B-\u065F]*ل[\u064B-\u065F]*ه[\u064B-\u065F]*\s+"
        r"ع[\u064B-\u065F]*ن[\u064B-\u065F]*(?:ه[\u064B-\u065F]*ا|ه[\u064B-\u065F]*م[\u064B-\u065F]*ا|ه[\u064B-\u065F]*م|ه[\u064B-\u065F]*ن|ه[\u064B-\u065F]*))\s*",
        "",
        after_man_clean,
    )
    candidate = after_man_clean.lstrip(" ،,:؛.-ـ\n")
    if sahabi and len(normalize_ar(candidate).split()) >= 3:
        # Guard: if only an early shaykh had an <a> tag and the remainder still starts
        # with an untagged isnad chain ('حدثنا محمد بن جعفر عن ...'), recurse on plain text!
        cand_norm = normalize_ar(candidate)
        if ISNAD_LEAK_RE.search(cand_norm[:100]):
            sub_sahabi, sub_matn = extract_sahabi_and_matn(candidate, raw_html=None)
            if sub_sahabi:
                return sub_sahabi, sub_matn
            if sub_matn != candidate:
                return sahabi, sub_matn
        return sahabi, candidate
    return None


def extract_sahabi_and_matn(
    text_original: str, *, raw_html: str | None = None
) -> tuple[str, str]:
    """Strip isnad chain and return (sahabi_name, matn_original) with fail-safe protection.

    Priority order:
    0. Optional HTML-assisted extraction when raw_html contains <a href='inr://man-...'> & <hadeeth-N>.
    1. Explicit Taraddi marker (both spelled-out 'رضي الله عنه' and Unicode ligatures ﵁-﵅).
    2. Classical isnad prefix + Tahwil ('ح') awareness -> last 'عن <صحابي> قال/أن' before Prophet anchor.
    3. Leading 'عن <صحابي>' for no-isnad books (Majma' al-Zawa'id, Sahih Mawarid).
    4. Fail-safe: never truncate to fewer than 3 normalized words.
    """
    if raw_html:
        html_res = _extract_via_html_tags(raw_html)
        if html_res is not None:
            return html_res

    raw = clean_raw_markup(text_original, preserve_newlines=True) if "<" in text_original else text_original.strip()
    if not raw:
        return "", ""

    unvocalized = strip_diacritics(raw).translate(ARABIC_CHAR_MAP)

    # Identify Prophet anchor and optional last Tahwil ('ح') before the Matn
    anchor = PROPHET_ANCHOR_RE.search(unvocalized)
    tahwil_search_limit = anchor.start() if anchor else min(len(unvocalized), 650)
    tahwil_matches = list(TAHWIL_RE.finditer(unvocalized[:tahwil_search_limit]))
    chain_start = tahwil_matches[-1].start() if tahwil_matches else 0

    # 1. Explicit Taraddi marker (spelled-out or Unicode ligature ﵁-﵅) after last Tahwil
    taraddi_window = unvocalized[chain_start:]
    taraddi_matches = list(TARADDI_RE.finditer(taraddi_window))
    if taraddi_matches:
        m = taraddi_matches[-1]
        abs_s1 = chain_start + m.start(1)
        abs_e1 = chain_start + m.end(1)
        abs_end = chain_start + m.end()
        sahabi = _clean_speaker_name(
            raw[
                _map_clean_pos_to_orig(raw, abs_s1) : _map_clean_pos_to_orig(
                    raw, abs_e1, include_trailing_diacritics=True
                )
            ]
        )
        cut_orig = _map_clean_pos_to_orig(raw, abs_end, include_trailing_diacritics=True)
        candidate = raw[cut_orig:].lstrip(" ،,:؛.-ـ\n")
        if len(normalize_ar(candidate).split()) >= 3:
            return sahabi, candidate

    # 2. Has classical isnad prefix -> search after last Tahwil up to Prophet anchor
    if ISNAD_PREFIX_RE.search(unvocalized[:120]) or tahwil_matches:
        window_end = anchor.start() if anchor else min(len(unvocalized), chain_start + 500)
        search_window = unvocalized[chain_start:window_end]
        an_matches = list(LAST_AN_BEFORE_QALA_RE.finditer(search_window))
        if an_matches:
            m = an_matches[-1]
            abs_s1 = chain_start + m.start(1)
            abs_e1 = chain_start + m.end(1)
            sahabi = _clean_speaker_name(
                raw[
                    _map_clean_pos_to_orig(raw, abs_s1) : _map_clean_pos_to_orig(
                        raw, abs_e1, include_trailing_diacritics=True
                    )
                ]
            )
            cut_orig = _map_clean_pos_to_orig(raw, abs_e1, include_trailing_diacritics=True)
            candidate = raw[cut_orig:].lstrip(" ،,:؛.-ـ\n")
            if len(normalize_ar(candidate).split()) >= 3:
                return sahabi, candidate
        if anchor:
            tail_an = re.search(
                r"(?:^|\s)عن\s+((?:(?!\sعن\s)[^\n،:؛\-]){2,45}?)\s*$",
                search_window,
            )
            sahabi = ""
            if tail_an:
                sahabi = _clean_speaker_name(
                    raw[
                        _map_clean_pos_to_orig(raw, chain_start + tail_an.start(1)) : _map_clean_pos_to_orig(
                            raw, chain_start + tail_an.end(1), include_trailing_diacritics=True
                        )
                    ]
                )
            cut_orig = _map_clean_pos_to_orig(raw, anchor.start())
            candidate = raw[cut_orig:].strip()
            if len(normalize_ar(candidate).split()) >= 3:
                return sahabi, candidate

    # 3. No isnad chain (e.g. Majma' al-Zawa'id / Sahih Mawarid): extract leading "عن <الصحابي>"
    lead = LAST_AN_BEFORE_QALA_RE.match(unvocalized[:140])
    if lead:
        sahabi = _clean_speaker_name(
            raw[
                _map_clean_pos_to_orig(raw, lead.start(1)) : _map_clean_pos_to_orig(
                    raw, lead.end(1), include_trailing_diacritics=True
                )
            ]
        )
        return sahabi, raw

    # Fail-safe: keep original text intact
    return "", raw


def classify_grade_text(
    verdict_text: str,
    *,
    has_other_authenticator: bool = False,
) -> tuple[GradeTier, str]:
    """Conservatively classify an Arabic grading snippet (never silently drop mixed verdicts).

    Returns (grade_tier, drop_reason). Only returns 'daif_consensus' when an unambiguous
    weak/fabricated verdict appears with NO authenticating signal anywhere in the verdict.
    """
    norm = normalize_ar(verdict_text)
    if not norm:
        return "unknown", ""

    head = norm[:220]
    has_auth = has_other_authenticator or bool(AUTH_RE.search(norm))
    has_consensus_weak = bool(CONSENSUS_WEAK_RE.search(head))
    has_opening_weak = bool(OPENING_WEAK_RE.search(head))
    has_any_weak = bool(WEAK_RE.search(head))

    # Strict Fail-Safe: if ANY authentication signal exists alongside weakening -> mukhtalaf
    if has_auth and (has_consensus_weak or has_opening_weak or has_any_weak):
        # Check if it's purely 'إسناده ضعيف والحديث صحيح بشواهده/لغيره' -> sahih/hasan
        if re.search(r"(?:صحيح لغيره|صحيح بشواهده|صح من وجه اخر)", norm):
            return "sahih", ""
        if re.search(r"(?:حسن لغيره|حسن بشواهده)", norm):
            return "hasan", ""
        return "mukhtalaf", ""

    # Unambiguous consensus weak / fabricated with ZERO authentication signals -> quarantine
    if (has_consensus_weak or has_opening_weak) and not has_auth:
        m = CONSENSUS_WEAK_RE.search(head) or OPENING_WEAK_RE.search(head)
        reason = m.group(0).strip() if m else "weak_verdict"
        return "daif_consensus", f"explicit_weak:{reason}"

    if has_auth:
        if SAHIH_SPECIFIC_RE.search(norm):
            return "sahih", ""
        if HASAN_SPECIFIC_RE.search(norm):
            return "hasan", ""
        return "sahih", ""

    if has_any_weak and not has_auth:
        return "daif_consensus", "weak_signal_no_auth"

    return "unknown", ""


def format_mukhtalaf_weakeners(weakeners: list[str], max_items: int = 3) -> str:
    """Keep at most the top 3 scholars who weakened a disputed hadith."""
    deduped = list(dict.fromkeys(w.strip() for w in weakeners if w and w.strip()))
    return "؛ ".join(deduped[:max_items])
