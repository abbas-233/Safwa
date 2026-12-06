from __future__ import annotations

import re

from scripts.pipeline.base_parser import BaseBookParser, parse_arabic_int, split_page_footnote
from scripts.pipeline.book_gate_runner import register_parser
from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    ISNAD_LEAK_RE,
    MAN_ANCHOR_RE,
    clean_raw_markup,
    expand_islamic_ligatures,
    extract_sahabi_and_matn,
    normalize_ar,
    strip_diacritics,
)
from scripts.pipeline.common_models import NarrationType, RawExtractedItem
from scripts.pipeline.local_dedupe import content_tokens

TITLE_SPAN_RE = re.compile(r'<span\s+data-type="title"[^>]*>.*?</span>', re.DOTALL | re.IGNORECASE)
LINK_SPAN_RE = re.compile(r'<span\s+id="link-[^"]*"[^>]*>\s*</span>', re.IGNORECASE)
EMPTY_HADEETH_PAIR_RE = re.compile(r"<hadeeth-\d+>\s*<hadeeth>", re.IGNORECASE)
HR_SPLIT_RE = re.compile(r"<hr\s*/?>", re.IGNORECASE)
BISMILLAH_RE = re.compile(r"^\s*﷽\s*")
FN_SUPERSCRIPT_RE = re.compile(r"\s*\(\^[٠-٩0-9]+\)\s*")

# Numbered hadith header (supports optional editorial prefixes like '(^١) ', '. ', 'وجد في نسخة زيادة: (^١) ',
# optional <hadeeth-N>, and marginal '(م)' either before or after the dash)
HADITH_NUM_HEAD_RE = re.compile(
    r"^\s*(?:(?:وجد\s+في\s+نسخة\s+زيادة\s*:?|\(\^?[٠-٩0-9]+\)|\.)\s*)*"
    r"(?:<hadeeth-\d+>\s*)?\[?\s*"
    r"([٠-٩0-9]{1,5}(?:\s*(?:\(م\)|م\s*(?:\([٠-٩0-9]+\))?))?)\s*[-–—]\s*"
    r"(\(م\)\s*)?"
)
LINE_HADITH_SPLIT_RE = re.compile(
    r"\n(?=\s*(?:(?:وجد\s+في\s+نسخة\s+زيادة\s*:?|\(\^?[٠-٩0-9]+\)|\.)\s*)*"
    r"(?:<hadeeth-\d+>\s*)?\[?\s*[٠-٩0-9]{1,5}"
    r"(?:\s*(?:\(م\)|م\s*(?:\([٠-٩0-9]+\))?))?\s*[-–—]\s*"
    r"(?!(?:بَاب|باب|كِتَاب|كتاب|أَبْوَاب|أبواب)\b))"
)

CHAPTER_HEAD_RE = re.compile(r"^(?:[٠-٩0-9]{1,4}\s*[-–—]\s*)?(?:باب|كتاب|ابواب)\b")
BARE_CHAPTER_NUM_RE = re.compile(
    r"^[\[\(]?[٠-٩0-9]+[\]\)]?(?:\s*[\[\(]?[٠-٩0-9]+[\]\)]?)*\s*[\.\-]*$"
)
MUSNAD_START_RE = re.compile(
    r"^(?:\[\s*)?(?:اخبرنا|اخبرني|حدثنا|حدثني|انبانا|انباني|سمعت)\b"
)

# Trailing Imam al-Nasa'i critical remark ('قال أبو عبد الرحمن:' / 'قال أبو عبد الرحمن، ﵀:')
NASAI_REMARK_UNVOC_RE = re.compile(
    r"(?:^|[\s»\.،؛:])(و?\s*قال\s+ابو\s+عبد\s+الرحمن(?:\s*[،,]?\s*(?:\uFD40|رحمه\s+الله|النسايي))?\s*:.*)",
    re.DOTALL,
)

# Standalone editorial lead-in lines before a numbered hadith (must NEVER be stitched onto prior hadith)
EDITORIAL_STANDALONE_LINE_RE = re.compile(
    r"^(?:وجد\s+في\s+نسخ[ةه]\s+زياد[ةه]|من\s+هامش\s+المطبوع|\(\^?[٠-٩0-9]+\)|\.+\s*$)"
)

# Pure secondary-chain pointer stubs with NO Matn and NO Ziyadah
MUTABAAH_END_RE = re.compile(
    r"(?:(?:نحوه|بنحوه|مثله|بمثله|مثل\s+ذلك|بمثل\s+ذلك|بنحو\s+ذلك|بهذا|بهذا\s+الاسناد|"
    r"نحو\s+هذا|مثل\s+حديث|بمثل\s+حديث|اختصره|بمعناه|مختصرا|"
    r"عن\s+النبي\s+صلي\s+الله\s+عليه\s+وسلم|عن\s+رسول\s+الله\s+صلي\s+الله\s+عليه\s+وسلم)"
    r"(?:\s+(?:سواء|ولم\s+يرفعه|موقوفا?|مرسلا?|تابعه\s+\S+(?:\s+\S+){0,4}))?|"
    r"مرسلا?|موقوفا?|قوله)\s*$"
)
ZIYADAH_IN_STUB_RE = re.compile(r"(?:غير\s+انه|الا\s+انه|وزاد|زاد\s+فيه|وقال\s+فيه|الا\s+ان)")
ISNAD_VARIANT_ONLY_RE = re.compile(
    r"^(?:اخبرنا|اخبرني|حدثنا|حدثني)\s+به\s+.*(?:ولم\s+يذكر|لم\s+يرفعه|مره\s+اخري|نحوه|مثله)"
)

# Hadith Qudsi detector (excludes Quranic quotations immediately followed by ﴿...﴾)
QUDSI_UNVOC_RE = re.compile(
    r"(?:يرويه\s+عن\s+ربه|فيما\s+يروي\s+عن\s+الله|فيما\s+يرويه\s+عن\s+ربه|"
    r"(?:قال|يقول)\s+الله\s+(?:تعالي|عز\s+وجل)(?![\-–—:،«\"\s]*﴿)|"
    r"قال\s+ربكم\b)"
)
PROPHET_ANCHOR_RE = re.compile(
    r"(?:رسول الله|النبي|صلي الله عليه وسلم|نبي الله|يرفعه|[\uFDFA\uFD4C])"
)
EXPLICIT_MAWQUF_REMARK_RE = re.compile(r"(?:الصواب\s+موقوف|هذا\s+موقوف|موقوف\s+علي|ولم\s+يرفعه)")

# Known Tabi'un / Imams appearing as direct speakers in rare Maqtu' entries in Nasa'i
KNOWN_TABIIN_SPEAKER_RE = re.compile(
    r"^(?:سفيان|ابراهيم|الشعبي|الحسن|عطاء|مجاهد|قتاده|الزهري|ابن سيرين|مسروق|علقمه|الاسود|سعيد بن جبير|سعيد بن المسيب|طاوس|مكحول|عمر بن عبد العزيز)\b"
)
# Explicit Sahabi subject inside a Tabi'i's report (distinguishes Mawquf from Maqtu';
# avoids bare 'علي' because 'على' normalizes to 'علي'!)
SAHABI_IN_MATN_RE = re.compile(
    r"(?:\b[وفبلك]?(?:ابن عباس|ابن عمر|ابن عمرو|ابن مسعود|عمر|ابو بكر|ابي بكر|عثمان|"
    r"عائشه|ام سلمه|انس|بلال|ابي هريره|ابو هريره|جابر بن عبد الله|ابي سعيد|حذيفه|معاذ|زيد بن ثابت)\b|"
    r"قال\s+عبد\s+الله\b|علي\s+بن\s+ابي\s+طالب|[\uFD41\uFD42\uFD43\uFD44\uFD45\uFD4D])"
)


def _map_clean_pos_to_orig(orig: str, target_clean_idx: int) -> int:
    """Map index in diacritic-stripped text back to its exact index in vocalized text."""
    diac_re = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u200B-\u200F\uFEFF]")
    clean_pos = 0
    i = 0
    n = len(orig)
    while i < n and clean_pos < target_clean_idx:
        if not diac_re.match(orig[i]):
            clean_pos += 1
        i += 1
    return i


def _strip_nasai_trailing_remark(matn_orig: str) -> tuple[str, str]:
    """Separate Imam al-Nasa'i's trailing 'قال أبو عبد الرحمن: ...' remark from the Matn."""
    if not matn_orig:
        return "", ""
    unvoc = strip_diacritics(matn_orig).translate(ARABIC_CHAR_MAP)
    m = NASAI_REMARK_UNVOC_RE.search(unvoc)
    if not m:
        return matn_orig, ""
    cut_idx = _map_clean_pos_to_orig(matn_orig, m.start(1))
    before = matn_orig[:cut_idx].rstrip(" \n\t-ـ")
    remark = matn_orig[cut_idx:].strip()
    return before, remark


def _is_mutabaah_stub_only(norm_text: str, raw_html_no_empty: str) -> bool:
    """True for secondary isnad pointers with NO substantive Matn and NO Ziyadah."""
    if "«" in raw_html_no_empty:
        return False
    if ZIYADAH_IN_STUB_RE.search(norm_text):
        return False
    words = norm_text.split()
    # Explicit isnad-only variant (e.g. #353: 'أخبرنا به قتيبة مرة أخرى ولم يذكر فيه...') even if wrapped in <hadeeth-N>
    if len(words) <= 28 and ISNAD_VARIANT_ONLY_RE.match(norm_text):
        return True
    if re.search(r"<hadeeth-\d+>\s*[^<\s]{4,}", raw_html_no_empty, re.IGNORECASE):
        return False
    if len(words) <= 38 and MUTABAAH_END_RE.search(norm_text):
        return True
    return False


def _fallback_extract_untagged_hadith(raw_html: str, cleaned: str) -> tuple[str, str]:
    """Fallback for the ~50 Nasa'i blocks lacking <hadeeth-N> tags (often using <a href='inr://man-...'>)."""
    man_matches = list(MAN_ANCHOR_RE.finditer(raw_html))
    if man_matches:
        # Exclude Imam al-Nasa'i's own trailing remark anchor (man-9712)
        non_nasai_mans = [m for m in man_matches if "man-9712" not in m.group(0)]
        if non_nasai_mans:
            last_man = non_nasai_mans[-1]
            sah = clean_raw_markup(last_man.group(1), preserve_newlines=False).strip(" ،,:؛.-ـ«»\"'()")
            after = clean_raw_markup(raw_html[last_man.end() :], preserve_newlines=True).lstrip(" ،,:؛.-ـ\n")
            after = re.sub(r"^(?:[\uFD41-\uFD45\uFD4D])\s*", "", after).lstrip(" ،,:؛.-ـ\n")
            if sah and len(normalize_ar(after).split()) >= 3 and not ISNAD_LEAK_RE.search(normalize_ar(after)[:80]):
                return sah, after
    # Handle 'نحوه، غير أنه قال: ...' or 'عن <فلان> ...' without tags
    unvoc = strip_diacritics(cleaned).translate(ARABIC_CHAR_MAP)
    m_z = re.search(r"(?:نحوه|مثله|بمثله)\s*[،,.:؛]?\s*(?:غير\s+انه|الا\s+انه|وزاد)", unvoc)
    if m_z:
        before_z = unvoc[: m_z.start()]
        an_ms = list(re.finditer(r"عن\s+([^\n،:؛\-]{2,40}?)\s*$", before_z))
        sah = ""
        if an_ms:
            m_an = an_ms[-1]
            s_i = _map_clean_pos_to_orig(cleaned, m_an.start(1))
            e_i = _map_clean_pos_to_orig(cleaned, m_an.end(1))
            sah = cleaned[s_i:e_i].strip(" ،,:؛.-ـ")
        cut_i = _map_clean_pos_to_orig(cleaned, m_z.start())
        return sah, cleaned[cut_i:].strip()
    return "", cleaned


@register_parser
class NasaiParser(BaseBookParser):
    """Dedicated parser for Sunan al-Nasa'i / al-Mujtaba (829 — Abu Ghuddah numbering).

    Field discoveries implemented:
    - File 829.json is clean Mujtaba text with NO Suyuti/Sindi commentary.
    - All 183 <hr> tags separate Shamela editorial footnotes ('تعليق الشاملة') -> split off cleanly.
    - Inline footnote superscripts '(^١)' are stripped from Matn text.
    - 5 editorially prefixed numbered hadiths ('(^١) ١٢٥ - (م)', 'وجد في نسخة زيادة: (^١) ٤٣٤ -', etc.)
      and 7 multi-page continuations (including #3755 spanning 5 pages and #4811) are recovered/stitched.
    - ~184 trailing Imam al-Nasa'i critical remarks ('قال أبو عبد الرحمن: ...') inside <hadeeth-N>
      are cleanly extracted out of Matn into grade_note_ar & raw_footnote.
    - Grade defaults to 'unknown' in Stage A (UNGRADED_BOOK_IDS -> inherits grades in Stage B).
    """

    book_id = 829

    def _fold_pointer(
        self,
        last_item: RawExtractedItem | None,
        *,
        vol: str | None,
        page_num: int | None,
        hadith_num: str | None,
        chapter_ar: str,
        remark: str = "",
    ) -> None:
        if last_item is not None:
            entry: dict[str, object] = {
                "vol": vol,
                "page_num": page_num,
                "hadith_num": hadith_num,
                "chapter_ar": chapter_ar,
                "grade_tier": "unknown",
                "narration_type": "mutabaah_pointer",
            }
            if remark:
                entry["nasai_remark"] = remark[:220]
            last_item.internal_takhrij.append(entry)

    def _finalize_block(
        self,
        block: dict[str, object],
        last_item: RawExtractedItem | None,
    ) -> RawExtractedItem | None:
        raw_html = FN_SUPERSCRIPT_RE.sub(" ", str(block["raw_html"])).strip()
        hr_note = str(block["hr_note"])
        num_str = str(block["num_raw"])
        vol = block["vol"]
        page_num = block["page_num"]
        chapter_ar = str(block["chapter_ar"])

        cleaned_block = clean_raw_markup(raw_html, preserve_newlines=True)
        if not cleaned_block:
            return None

        # Strip trailing Imam al-Nasa'i remark BEFORE stub check so stubs followed by a remark (e.g. #648) fold cleanly
        cleaned_no_remark, pre_remark = _strip_nasai_trailing_remark(cleaned_block)
        block_norm = normalize_ar(cleaned_no_remark or cleaned_block)

        if _is_mutabaah_stub_only(block_norm, raw_html):
            self._fold_pointer(
                last_item,
                vol=vol,  # type: ignore[arg-type]
                page_num=page_num,  # type: ignore[arg-type]
                hadith_num=num_str,
                chapter_ar=chapter_ar,
                remark=pre_remark,
            )
            return None

        # Primary extraction: HTML-assisted (<a href='inr://man-...'> + <hadeeth-N>) -> Taraddi -> Tahwil -> Anchor
        sahabi, matn_orig = extract_sahabi_and_matn(cleaned_block, raw_html=raw_html)

        # Separate trailing 'قال أبو عبد الرحمن: ...' remark from extracted Matn
        matn_clean_orig, nasai_remark = _strip_nasai_trailing_remark(matn_orig)
        if not nasai_remark and pre_remark and pre_remark not in matn_clean_orig:
            nasai_remark = pre_remark
        if matn_clean_orig:
            matn_orig = matn_clean_orig

        matn_norm = normalize_ar(matn_orig)

        # Fallback if untagged block leaked isnad or missed sahabi
        if (not sahabi or ISNAD_LEAK_RE.search(matn_norm[:80])) and "<hadeeth-" not in raw_html.lower():
            fb_sah, fb_matn = _fallback_extract_untagged_hadith(raw_html, cleaned_no_remark or cleaned_block)
            fb_matn, fb_rem = _strip_nasai_trailing_remark(fb_matn)
            if fb_rem and not nasai_remark:
                nasai_remark = fb_rem
            fb_norm = normalize_ar(fb_matn)
            if len(fb_norm.split()) >= 3 and not ISNAD_LEAK_RE.search(fb_norm[:80]):
                if fb_sah:
                    sahabi = fb_sah
                matn_orig = fb_matn
                matn_norm = fb_norm

        # Guard: if stripped Matn still has < 2 meaningful content words (e.g. pure pointer), fold it
        if len(matn_norm.split()) < 3 or len(content_tokens(matn_norm)) < 2:
            self._fold_pointer(
                last_item,
                vol=vol,  # type: ignore[arg-type]
                page_num=page_num,  # type: ignore[arg-type]
                hadith_num=num_str,
                chapter_ar=chapter_ar,
                remark=nasai_remark,
            )
            return None

        # Strip leftover editorial brackets around single words only if whole matn is bracketed
        if matn_orig.startswith("[") and matn_orig.endswith("]"):
            matn_orig = matn_orig[1:-1].strip()
            matn_norm = normalize_ar(matn_orig)

        # Narration type classification
        remark_norm = normalize_ar(nasai_remark)
        has_prophet = bool(PROPHET_ANCHOR_RE.search(matn_norm))
        sah_norm = normalize_ar(sahabi)
        matn_unvoc_with_quran_brackets = strip_diacritics(
            expand_islamic_ligatures(matn_orig)
        ).translate(ARABIC_CHAR_MAP)

        if QUDSI_UNVOC_RE.search(matn_unvoc_with_quran_brackets):
            ntype: NarrationType = "qudsi"
        elif not has_prophet and KNOWN_TABIIN_SPEAKER_RE.match(sah_norm) and (
            re.search(r"^(?:سمعت|كان|قال)\s+", matn_norm) or "يتشهد" in matn_norm
        ):
            # If the Tabi'i is reporting a Sahabi's statement/action -> mawquf; pure Tabi'i saying -> maqtu
            if SAHABI_IN_MATN_RE.search(matn_norm) or SAHABI_IN_MATN_RE.search(matn_orig):
                ntype = "mawquf"
            else:
                ntype = "maqtu"
        elif not has_prophet and EXPLICIT_MAWQUF_REMARK_RE.search(remark_norm):
            ntype = "mawquf"
        else:
            ntype = "marfu"

        # Preserve Imam al-Nasa'i's critical remark in grade_note_ar and combined raw_footnote
        if nasai_remark:
            grade_note = f"تعليق النسائي: {nasai_remark[:320]}"
        else:
            grade_note = "غير محكوم في الطبعة (يورّث حكمه في المرحلة 3 العالمية)"

        footnote_parts = [p for p in (nasai_remark, hr_note) if p]
        combined_fn = " | ".join(footnote_parts)

        return self.make_item(
            hadith_num=num_str,
            vol=vol,  # type: ignore[arg-type]
            page_num=page_num,  # type: ignore[arg-type]
            chapter_ar=chapter_ar,
            sahabi_name=sahabi,
            matn_original=matn_orig,
            grade_tier="unknown",
            grade_authenticated_by="",
            grade_note_ar=grade_note,
            narration_type=ntype,
            raw_footnote=combined_fn,
        )

    def parse(self) -> list[RawExtractedItem]:
        raw_blocks: list[dict[str, object]] = []
        current_open: dict[str, object] | None = None

        for idx1, vol, page_num, raw_text, chapter_ar in self.iter_author_pages(skip_non_author=True):
            # 1. Split off <hr> Shamela editorial footnotes (183/183 are '(تعليق الشاملة)')
            hr_parts = HR_SPLIT_RE.split(raw_text, maxsplit=1)
            body_html = hr_parts[0]
            hr_note = clean_raw_markup(hr_parts[1], preserve_newlines=False) if len(hr_parts) > 1 else ""

            # Defense-in-depth underscore footnote split
            body_html, u_fn = split_page_footnote(body_html)
            if u_fn:
                hr_note = f"{hr_note} | {clean_raw_markup(u_fn, preserve_newlines=False)}".strip(" |")

            has_heading_on_page = bool(TITLE_SPAN_RE.search(body_html)) or bool(
                self.heading_tracker.headings_on_page(idx1)
            )
            if has_heading_on_page:
                current_open = None

            work_html = TITLE_SPAN_RE.sub("", body_html)
            work_html = LINK_SPAN_RE.sub("", work_html)
            work_html = EMPTY_HADEETH_PAIR_RE.sub("", work_html)
            work_html = BISMILLAH_RE.sub("", work_html).strip()
            if not work_html:
                continue

            chunks = [c.strip() for c in LINE_HADITH_SPLIT_RE.split(work_html) if c.strip()]
            for ci, chunk in enumerate(chunks):
                m_num = HADITH_NUM_HEAD_RE.match(chunk)
                if m_num:
                    raw_num = m_num.group(1).translate(ARABIC_CHAR_MAP).strip()
                    if m_num.group(2) and "م" not in raw_num:
                        raw_num = f"{raw_num} (م)"
                    rest_html = chunk[m_num.end() :].strip()
                    rest_norm = normalize_ar(clean_raw_markup(rest_html, preserve_newlines=True))
                    if CHAPTER_HEAD_RE.match(rest_norm) and not MUSNAD_START_RE.match(rest_norm[:80]):
                        continue
                    rec: dict[str, object] = {
                        "idx1": idx1,
                        "vol": vol,
                        "page_num": page_num,
                        "chapter_ar": chapter_ar,
                        "num_raw": raw_num,
                        "raw_html": rest_html,
                        "hr_note": hr_note,
                    }
                    raw_blocks.append(rec)
                    current_open = rec
                else:
                    cl = clean_raw_markup(chunk, preserve_newlines=False)
                    if not cl or BARE_CHAPTER_NUM_RE.match(cl):
                        continue
                    nm = normalize_ar(cl)
                    # Skip standalone editorial lead-in lines (e.g. 'وجد في نسخة زيادة: (^١)')
                    if EDITORIAL_STANDALONE_LINE_RE.match(nm):
                        continue
                    # Skip blank fiqh legal contract templates in Kitab al-Muzara'ah (p5818..p5827)
                    if "هذا كتاب كتبه فلان" in nm or "هذا ما اشترك عليه فلان" in nm:
                        continue
                    # Stitch genuine multi-page continuations (#3755, #3919, #3977, #4359, #4521, #4532, #4811)
                    if ci == 0 and current_open is not None and not has_heading_on_page and len(nm.split()) >= 4:
                        current_open["raw_html"] = str(current_open["raw_html"]) + "\n" + chunk
                        if hr_note:
                            prev_hr = str(current_open["hr_note"])
                            current_open["hr_note"] = f"{prev_hr} | {hr_note}".strip(" |")

        items: list[RawExtractedItem] = []
        for blk in raw_blocks:
            last_it = items[-1] if items else None
            item = self._finalize_block(blk, last_it)
            if item is not None:
                items.append(item)
        return items
