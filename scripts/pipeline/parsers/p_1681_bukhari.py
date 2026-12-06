from __future__ import annotations

import re

from scripts.pipeline.base_parser import BaseBookParser, parse_arabic_int, split_page_footnote
from scripts.pipeline.book_gate_runner import register_parser
from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    HADEETH_TAG_RE,
    ISNAD_LEAK_RE,
    MAN_ANCHOR_RE,
    clean_raw_markup,
    extract_sahabi_and_matn,
    normalize_ar,
    strip_diacritics,
)
from scripts.pipeline.common_models import GradeTier, NarrationType, RawExtractedItem
from scripts.pipeline.local_dedupe import content_tokens

TITLE_SPAN_RE = re.compile(
    r'(?:(?:^|\n)\s*[٠-٩0-9]{1,3}\s*[-–—]\s*)?<span\s+data-type="title"[^>]*>.*?</span>',
    re.DOTALL | re.IGNORECASE,
)
LINK_SPAN_RE = re.compile(r'<span\s+id="link-[^"]*"[^>]*>\s*</span>', re.IGNORECASE)
EMPTY_HADEETH_PAIR_RE = re.compile(r"<hadeeth-\d+>\s*<hadeeth>", re.IGNORECASE)
BISMILLAH_RE = re.compile(r"^\s*﷽\s*")

# Numbered hadith header (supports optional <hadeeth-N>, compound ranges '٤٠٨ - ٤٠٩ -', '١٣٩٠ م (٢) -', '١٧٧٤ (م) حَدَّثَنَا')
HADITH_NUM_HEAD_RE = re.compile(
    r"^\s*(?:<hadeeth-\d+>\s*)?\[?\s*"
    r"([٠-٩0-9]{1,5}(?:\s*[-–—]\s*[٠-٩0-9]{1,5})*(?:\s*(?:\(م\)|م\s*(?:\([٠-٩0-9]+\))?))?)\s*"
    r"(?:[-–—]\s*|(?=(?:حَدَّثَنَا|حَدَّثَنِي|أَخْبَرَنَا|أَخْبَرَنِي|وَعَنِ|عَنْ)))"
)
# Split on newlines preceding a numbered hadith (allowing optional <hadeeth-N> before the number, e.g. #352)
LINE_HADITH_SPLIT_RE = re.compile(
    r"\n(?=\s*(?:<hadeeth-\d+>\s*)?\[?\s*[٠-٩0-9]{1,5}"
    r"(?:\s*(?:\(م\)|م\s*(?:\([٠-٩0-9]+\))?))?\s*"
    r"(?:[-–—]\s*|(?=(?:حَدَّثَنَا|حَدَّثَنِي|أَخْبَرَنَا|أَخْبَرَنِي)))"
    r"(?!(?:بَاب|باب|كِتَاب|كتاب|أَبْوَاب|أبواب)\b))"
)
# Inline sub-numbers inside a single continuous Bukhari hadith (e.g. '، ٣٠٠ - وَكَانَ...')
INLINE_SUBNUM_RE = re.compile(r"(?<=[،.:؛\s])([٠-٩0-9]{1,5})\s*[-–—]\s*(?=[وإأآا-ي])")

CHAPTER_HEAD_RE = re.compile(r"^(?:[٠-٩0-9]{1,4}\s*[-–—]\s*)?(?:باب|كتاب|ابواب)\b")
MUSNAD_START_RE = re.compile(r"^(?:\[\s*)?(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|انباني|سمعت)\b")
MUALLAQ_START_RE = re.compile(
    r"^(?:وقال|قال|ويذكر عن|يروي عن|وروي|ويقال عن|ذكر عن)\s+([^\n،:؛.\-]{2,45})"
)
TAMRID_RE = re.compile(r"^(?:ويذكر|يذكر|يروي|ويروي|ويقال|يقال|قيل)\b")
POINTER_STUB_RE = re.compile(r"^(?:قاله|فيه عن|ويذكر فيه عن|يروي فيه عن|قال [^\n]{2,30} عن النبي)\b")
MUTABAAH_END_RE = re.compile(
    r"(?:نحوه|مثله|بمثله|بهذا|اختصره|بمعناه|مختصرا|"
    r"فذكر الحديث|وذكر الحديث|فذكره|بذلك(?:\s+يعني\s+حديث[^\n]{0,45})?|"
    r"يعني\s+حديث[^\n]{0,45}|في\s+بدر\s+يعني[^\n]{0,35}|"
    r"عن النبي صلي الله عليه وسلم|عن رسول الله صلي الله عليه وسلم)\s*$"
)
FIRABRI_NOTE_RE = re.compile(r"^(?:قال الفربري|قال ابو عبد الله)\b")
SAME_ISNAD_RE = re.compile(r"^(?:وباسناده|وبهذا الاسناد|بهذا الاسناد|باسناده)\b")
DIRECT_SAHABI_CUE_RE = re.compile(
    r"(?:^|\s)(?:عن|يعني|حدثتني اختي|حدثتني|وسالنا|وكان|وان|ان|يا)\s+"
    r"(ابو بكر|ابي بكر|عمر بن الخطاب|عمر|عثمان|علي|ابن عباس|عبد الله بن عباس|ابن عمر|عبد الله بن عمر|"
    r"ابن مسعود|عبد الله بن مسعود|انس بن مالك|انس|ابو هريره|ابي هريره|ابا هريره|عايشه|عائشه|"
    r"جابر بن عبد الله|جابر|ابو سعيد|ابي سعيد|ابو ذر|ابا ذر|ابي ذر|حفصه|ام سلمه|اسماء|عروه بن الزبير|"
    r"معاذ|حذيفه|ابي بن كعب|ابو موسي|ابي موسي|البراء|سهل بن سعد|عبد الله بن عمرو|سعد|المغيره|الزبير|بلال|رافع بن خديج|الصعب)\b"
)

PROPHET_MENTION_RE = re.compile(
    r"(?:رسول الله|النبي|صلي الله عليه وسلم|[\uFDFA\uFD4C]|<hadeeth-\d+>)"
)
QUDSI_RE = re.compile(
    r"(?:يرويه عن ربه|فيما يروي عن الله|فيما يرويه عن ربه|"
    r"قال الله تعالي|قال الله عز وجل|يقول الله تعالي|يقول الله عز وجل|قال ربكم)"
)

# Well-known Sahabah frequently quoted in Bukhari's Tarajim (to distinguish mawquf vs maqtu)
KNOWN_SAHABAH_RE = re.compile(
    r"^(?:ابو بكر|عمر(?! بن عبد العزيز)|عثمان|علي|ابن عباس|عبد الله بن عباس|ابن عمر|عبد الله بن عمر|"
    r"ابن مسعود|عبد الله بن مسعود|انس|ابو هريره|عايشه|عائشه|عمار|جابر|ابو سعيد|ابو الدرداء|"
    r"معاذ|حذيفه|ابي بن كعب|سلمان|ابو ذر|ابو موسي|البراء|سمره|ابو ايوب|زيد بن ثابت|"
    r"عبد الله بن عمرو|سهل بن سعد|ابو امامه|عمرو بن العاص|ابو طلحه|ام سلمه|خباب|المغيره|"
    r"سعد|طلحه|الزبير|بلال|عبد الرحمن بن عوف|ابو عبيده|عقبه بن عامر|عمران بن حصين|"
    r"وايله|ابو برزه|ابو بكره|اسامه بن زيد|الحسن بن علي|الحسين بن علي|فاطمه|حفصه|ام حبيبه|"
    r"ابن الزبير|معاويه|ابو قتاده|النواس|شداد بن اوس|ثوبان|انس بن مالك|جندب|سلمه بن الاكوع)\b"
)


def _normalize_hadith_num_str(raw_num: str) -> str:
    s = raw_num.translate(ARABIC_CHAR_MAP).strip()
    # Normalize compound ranges like '408  - 409' or '408 - 409 - 410' -> '408-409' / '408-410'
    range_nums = re.findall(r"\d+", s)
    if "م" not in s and len(range_nums) >= 2 and re.fullmatch(r"\d+(?:\s*[-–—]\s*\d+)+", s):
        return f"{range_nums[0]}-{range_nums[-1]}"
    return s


def _detect_inline_subnums(body_text: str, start_num: int | None, end_num: int | None = None) -> str | None:
    """Detect sequential inline sub-numbers (like 299 -> 300, 301 on page 516)."""
    if start_num is None:
        return None
    last = end_num if end_num is not None else start_num
    clean_no_tags = clean_raw_markup(body_text, preserve_newlines=False)
    expected = last + 1
    for m in INLINE_SUBNUM_RE.finditer(clean_no_tags):
        val = parse_arabic_int(m.group(1))
        if val == expected:
            last = val
            expected += 1
    if last > start_num:
        return f"{start_num}-{last}"
    return str(start_num)


def _strip_outer_brackets(text: str) -> str:
    s = text.strip()
    if s.startswith("[") and s.endswith("]"):
        return s[1:-1].strip()
    return s


def _is_mutabaah_stub_only(norm_text: str, raw_html_no_empty: str) -> bool:
    """True for secondary isnad pointers with NO Matn (e.g. '#99 (م)', '#221', '#2242', '#3964', '#5277', '#6278')."""
    if "«" in raw_html_no_empty:
        return False
    # If there is a non-empty <hadeeth-N> with real quoted text inside, it's NOT a stub
    if re.search(r"<hadeeth-\d+>\s*[^<\s]{4,}", raw_html_no_empty, re.IGNORECASE):
        return False
    words = norm_text.split()
    if len(words) <= 35 and MUTABAAH_END_RE.search(norm_text):
        return True
    if FIRABRI_NOTE_RE.match(norm_text) and len(words) <= 30:
        return True
    # Pure isnad chain or lexical/mutaba'ah variant note with no <hadeeth> and no prophetic speech
    if (
        len(words) <= 35
        and ISNAD_LEAK_RE.match(norm_text)
        and not PROPHET_MENTION_RE.search(norm_text)
        and (
            not re.search(r"\b(?:قال|قالت|يقول)\s+(?:ان|لا|ما|من|اذا|كان)", norm_text)
            or "تابعه" in norm_text
        )
    ):
        return True
    return False


def _sanitize_sahabi(name: str) -> str:
    """Reject corrupted multi-clause sentence fragments accidentally captured as sahabi_name."""
    s = name.strip(" ،,:؛.-«»\"")
    unvoc = strip_diacritics(s)
    if not s or len(unvoc) > 80 or "." in s or "«" in s or "»" in s:
        return ""
    if re.search(r"\b(?:يصلي|فكان|يقول|فقال|حدثنا|اخبرنا)\b", normalize_ar(s)):
        return ""
    return s


def _extract_bukhari_sahabi_and_matn(cleaned_block: str, raw_block: str) -> tuple[str, str]:
    """Bukhari-specific extractor that strictly respects <hadeeth-N> even when trailing isnad lacks <a> tags (#7102)."""
    m_htag = HADEETH_TAG_RE.search(raw_block)
    if m_htag:
        isnad_html = raw_block[: m_htag.start()]
        matn_html = raw_block[m_htag.end() :]
        matn_clean_orig = _strip_outer_brackets(clean_raw_markup(matn_html, preserve_newlines=True))
        if len(content_tokens(normalize_ar(matn_clean_orig))) >= 2:
            # Check gap after last <a> tag before <hadeeth-N> for untagged final narrator (e.g. #7102 'سمعت أبا وائل يقول:')
            anchors = list(MAN_ANCHOR_RE.finditer(isnad_html))
            gap_html = isnad_html[anchors[-1].end() :] if anchors else isnad_html
            gap_clean = clean_raw_markup(gap_html, preserve_newlines=False)
            gap_norm = normalize_ar(gap_clean)
            sahabi = ""
            if gap_norm and re.search(r"\b(?:حدثنا|حدثني|اخبرنا|اخبرني|سمعت|عن)\b", gap_norm):
                # Prefer explicit untagged final narrator in the gap over earlier shaykh <a> tag
                m_gap = list(
                    re.finditer(
                        r"(?:عن|سمعت|سمع|اخبرني|حدثني)\s+([^\n،:؛.\-«»]{2,40}?)(?:\s+(?:يقول|تقول|قال|قالت|ان|انه|رضي|﵁|﵂|﵄)|[\s،:؛.\-]*$)",
                        gap_clean,
                    )
                )
                if m_gap:
                    sahabi = _sanitize_sahabi(m_gap[-1].group(1))
            if not sahabi and anchors:
                sahabi = _sanitize_sahabi(clean_raw_markup(anchors[-1].group(1), preserve_newlines=False))
            if not sahabi:
                s2, _ = extract_sahabi_and_matn(cleaned_block, raw_html=raw_block)
                sahabi = _sanitize_sahabi(s2)
            return sahabi, matn_clean_orig

    sahabi, matn_orig = extract_sahabi_and_matn(cleaned_block, raw_html=raw_block)
    # Fallback for untagged-matn hadiths that STILL have <a> narrator anchors and leaked isnad (e.g. #4010)
    if ISNAD_LEAK_RE.search(normalize_ar(matn_orig)[:80]):
        anchors = list(MAN_ANCHOR_RE.finditer(raw_block))
        if anchors:
            last_a = anchors[-1]
            tail = _strip_outer_brackets(clean_raw_markup(raw_block[last_a.end() :], preserve_newlines=True))
            tail = re.sub(r"^[،,:؛.\-\s]+", "", tail)
            if len(content_tokens(normalize_ar(tail))) >= 3:
                return _sanitize_sahabi(clean_raw_markup(last_a.group(1), preserve_newlines=False)), tail
    return _sanitize_sahabi(sahabi), matn_orig


@register_parser
class BukhariParser(BaseBookParser):
    """Dedicated parser for Sahih al-Bukhari (1681 — Sultaniyyah / Zuhayr al-Nasir)."""

    book_id = 1681

    def _classify_tarjamah_narration(
        self, raw_html: str, cleaned: str
    ) -> tuple[NarrationType, str, str, str] | None:
        """Extract a Mu'allaq / Mawquf / Maqtu narration from an unnumbered Tarjamah chunk."""
        norm = normalize_ar(cleaned)
        if len(norm.split()) < 5:
            return None

        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        kept_lines: list[str] = []
        for idx, ln in enumerate(lines):
            ln_norm = normalize_ar(ln)
            if idx == 0 and CHAPTER_HEAD_RE.match(ln_norm):
                split_m = re.search(r"(?:وَقَالَ|وَقال|وَقَوْلُ|وَيُذْكَرُ|فِيهِ عَنْ)", ln)
                if split_m:
                    kept_lines.append(ln[split_m.start() :].strip())
                continue
            kept_lines.append(ln)

        candidate = "\n".join(kept_lines).strip()
        if not candidate:
            return None
        cand_norm = normalize_ar(candidate)
        cand_words = cand_norm.split()
        if len(cand_words) < 5:
            return None

        # Skip pointer-only stubs like 'قاله ابن عباس عن النبي ﷺ' / 'قال ابن عباس عن النبي ﷺ فيه مالك'
        if POINTER_STUB_RE.match(cand_norm) and len(cand_words) <= 14 and "«" not in candidate:
            return None

        m_muallaq = MUALLAQ_START_RE.match(cand_norm)
        has_prophet = bool(PROPHET_MENTION_RE.search(raw_html) or PROPHET_MENTION_RE.search(cand_norm))
        has_prophetic_tarjamah = bool(
            re.search(r"(?:وقول النبي|قول النبي|لقول النبي|عن النبي|عن رسول الله)", cand_norm)
        )

        if not m_muallaq and not has_prophetic_tarjamah:
            return None

        if has_prophet or has_prophetic_tarjamah:
            sahabi, matn = extract_sahabi_and_matn(candidate, raw_html=raw_html)
            if not sahabi and m_muallaq:
                sp_clean = m_muallaq.group(1).strip()
                if KNOWN_SAHABAH_RE.match(sp_clean):
                    sahabi = sp_clean
            if len(content_tokens(normalize_ar(matn))) < 3:
                return None
            is_tamrid = bool(TAMRID_RE.match(cand_norm))
            note = (
                "معلّق بصيغة التمريض في تراجم صحيح البخاري"
                if is_tamrid
                else "معلّق بصيغة الجزم في تراجم صحيح البخاري"
            )
            return "muallaq", sahabi, matn, note

        assert m_muallaq is not None
        raw_speaker_norm = m_muallaq.group(1).strip()
        orig_sp_m = re.match(
            r"^(?:وَقَالَ|قَالَ|وقال|قال|وَيُذْكَرُ عَنْ|يُرْوَى عَنْ|وَرَوَى)\s+([^\n،:؛.\-«»]{2,45}?)(?:\s*[:،]|(?=\s+(?:إِنَّ|لَا|مَا|مَنْ|كُنَّا|كَانَ|نَسَخَ|تَفَقَّهُوا|ثَلَاثٌ|إِذَا)))",
            candidate,
        )
        speaker = orig_sp_m.group(1).strip() if orig_sp_m else raw_speaker_norm.split()[0]
        speaker_norm = normalize_ar(speaker)

        if re.match(r"^(?:ابو عبد الله|غيره|بعضهم|الفربري|الشيخ الامام)", speaker_norm):
            return None

        if KNOWN_SAHABAH_RE.match(speaker_norm):
            return "mawquf", speaker, candidate, "أثر موقوف في تراجم صحيح البخاري"
        return "maqtu", speaker, candidate, "أثر مقطوع في تراجم صحيح البخاري"

    def _fold_pointer(
        self,
        last_item: RawExtractedItem | None,
        *,
        vol: str | None,
        page_num: int | None,
        hadith_num: str | None,
        chapter_ar: str,
    ) -> None:
        if last_item is not None:
            last_item.internal_takhrij.append(
                {
                    "vol": vol,
                    "page_num": page_num,
                    "hadith_num": hadith_num,
                    "chapter_ar": chapter_ar,
                    "grade_tier": "sahih",
                    "narration_type": "mutabaah_pointer",
                }
            )

    def _parse_single_numbered_block(
        self,
        *,
        raw_block: str,
        raw_num: str,
        vol: str | None,
        page_num: int | None,
        chapter_ar: str,
        footnote_text: str,
        last_item: RawExtractedItem | None,
    ) -> RawExtractedItem | None:
        cleaned_block = _strip_outer_brackets(clean_raw_markup(raw_block, preserve_newlines=True))
        if not cleaned_block:
            return None
        block_norm = normalize_ar(cleaned_block)

        # Exclude false chapter-heading lines like '٨ - بَابُ مَسْحِ الْيَدِ...'
        if CHAPTER_HEAD_RE.match(block_norm) and not MUSNAD_START_RE.search(block_norm[:120]):
            return None

        primary_int = parse_arabic_int(raw_num)
        num_str = _normalize_hadith_num_str(raw_num)
        if "م" not in num_str and primary_int is not None:
            m_rng = re.fullmatch(r"(\d+)-(\d+)", num_str)
            end_int = int(m_rng.group(2)) if m_rng else primary_int
            num_str = _detect_inline_subnums(raw_block, primary_int, end_int) or num_str

        # Fold pure secondary-chain pointers ('#221 ... عن النبي ﷺ.', '#511 (م) ... نحوه.') into previous item
        if _is_mutabaah_stub_only(block_norm, raw_block):
            self._fold_pointer(
                last_item, vol=vol, page_num=page_num, hadith_num=num_str, chapter_ar=chapter_ar
            )
            return None

        is_musnad = bool(MUSNAD_START_RE.match(block_norm[:60])) or "<a href=" in raw_block.lower()
        is_muallaq_num = (
            not MUSNAD_START_RE.match(block_norm[:60])
            and bool(MUALLAQ_START_RE.match(block_norm[:80]))
            and not bool(re.match(r"^(?:قال لي|قال لنا|حدثنا|حدثني|اخبرنا)", block_norm[:40]))
        )

        sahabi, matn_orig = _extract_bukhari_sahabi_and_matn(cleaned_block, raw_block)
        matn_norm = normalize_ar(matn_orig)

        # Guard: if stripped Matn has < 2 meaningful content words (e.g. only 'عن النبي ﷺ' or 'مثله'), fold as pointer
        if len(matn_norm.split()) < 3 or len(content_tokens(matn_norm)) < 2:
            self._fold_pointer(
                last_item, vol=vol, page_num=page_num, hadith_num=num_str, chapter_ar=chapter_ar
            )
            return None

        # Fallback 1: extract explicitly named Sahabi from opening of Matn (e.g. #330, #1173, #1324, #1408, #1646, #3013)
        if not sahabi:
            m_lead_sah = re.match(
                r"^(?:«\s*)?(?:وان|ان|عن)\s+([^\n،:؛.\-]{2,35}?)\s+(?:كان|قال|قالت|سال|اتي|صلي|سمع|راي)\b",
                matn_norm,
            )
            if m_lead_sah and KNOWN_SAHABAH_RE.match(m_lead_sah.group(1)):
                sahabi = _sanitize_sahabi(m_lead_sah.group(1))
        if not sahabi:
            m_cue = DIRECT_SAHABI_CUE_RE.search(matn_norm[:95])
            if m_cue:
                sahabi = _sanitize_sahabi(m_cue.group(1))

        # Fallback 2: inherit Sahabi from immediately preceding hadith for direct continuations / 'وبإسناده' / 'وقالت:'
        if not sahabi and last_item is not None and _sanitize_sahabi(last_item.sahabi_name):
            no_new_chain = not MUSNAD_START_RE.match(block_norm[:60])
            if SAME_ISNAD_RE.match(block_norm[:60]) or SAME_ISNAD_RE.match(matn_norm[:60]) or no_new_chain:
                sahabi = _sanitize_sahabi(last_item.sahabi_name)

        grade_tier: GradeTier = "sahih"
        grade_auth = "البخاري"
        if is_muallaq_num and not is_musnad:
            ntype: NarrationType = "muallaq"
            if TAMRID_RE.match(block_norm[:60]):
                grade_note = "معلّق بصيغة التمريض في صحيح البخاري"
                grade_tier = "unknown"
                grade_auth = ""
            else:
                grade_note = "معلّق مرقّم في صحيح البخاري"
        elif QUDSI_RE.search(matn_norm):
            ntype = "qudsi"
            grade_note = "حديث قدسي في صحيح البخاري"
        else:
            ntype = "marfu"
            grade_note = "صحيح (صحيح البخاري)"

        return self.make_item(
            hadith_num=num_str,
            vol=vol,
            page_num=page_num,
            chapter_ar=chapter_ar,
            sahabi_name=sahabi,
            matn_original=matn_orig,
            grade_tier=grade_tier,
            grade_authenticated_by=grade_auth,
            grade_note_ar=grade_note,
            narration_type=ntype,
            raw_footnote=footnote_text,
        )

    def parse(self) -> list[RawExtractedItem]:
        items: list[RawExtractedItem] = []
        number_pages: dict[str, int] = self.indexes.get("number_pages", {})

        for idx1, vol, page_num, raw_text, chapter_ar in self.iter_author_pages(skip_non_author=True):
            body_html, footnote_html = split_page_footnote(raw_text)

            # Recover footnote-placed Bukhari manuscript hadiths (e.g. p311 '#173 - [حَدَّثَنَا...]')
            if not body_html and footnote_html and HADITH_NUM_HEAD_RE.match(footnote_html):
                body_html = footnote_html
                footnote_html = ""

            # Strip title/link spans, Bismillah, AND trailing empty '<hadeeth-N> <hadeeth>' pairs first
            work_html = TITLE_SPAN_RE.sub("", body_html)
            work_html = LINK_SPAN_RE.sub("", work_html)
            work_html = EMPTY_HADEETH_PAIR_RE.sub("", work_html)
            work_html = BISMILLAH_RE.sub("", work_html).strip()
            if not work_html:
                continue

            chunks = [c.strip() for c in LINE_HADITH_SPLIT_RE.split(work_html) if c.strip()]
            has_numbered_on_page = any(HADITH_NUM_HEAD_RE.match(c) for c in chunks)

            for chunk in chunks:
                m_num = HADITH_NUM_HEAD_RE.match(chunk)
                if m_num:
                    raw_num = m_num.group(1)
                    rest_html = chunk[m_num.end() :].strip()
                    last_it = items[-1] if items else None
                    item = self._parse_single_numbered_block(
                        raw_block=rest_html,
                        raw_num=raw_num,
                        vol=vol,
                        page_num=page_num,
                        chapter_ar=chapter_ar,
                        footnote_text=footnote_html,
                        last_item=last_it,
                    )
                    if item is not None:
                        items.append(item)
                else:
                    cleaned_c = clean_raw_markup(chunk, preserve_newlines=True)
                    norm_c = normalize_ar(cleaned_c)
                    if not norm_c:
                        continue
                    if _is_mutabaah_stub_only(norm_c, chunk):
                        self._fold_pointer(
                            items[-1] if items else None,
                            vol=vol,
                            page_num=page_num,
                            hadith_num=None,
                            chapter_ar=chapter_ar,
                        )
                        continue

                    if MUSNAD_START_RE.match(norm_c[:60]) or (
                        "<hadeeth-" in chunk.lower() and not has_numbered_on_page
                    ):
                        meta_num = number_pages.get(str(idx1)) if not has_numbered_on_page else None
                        num_str = str(meta_num) if meta_num is not None else None
                        sahabi, matn_orig = _extract_bukhari_sahabi_and_matn(cleaned_c, chunk)
                        matn_norm = normalize_ar(matn_orig)
                        if not sahabi and items and _sanitize_sahabi(items[-1].sahabi_name):
                            if SAME_ISNAD_RE.match(norm_c[:60]) or not MUSNAD_START_RE.match(norm_c[:60]):
                                sahabi = _sanitize_sahabi(items[-1].sahabi_name)
                        if len(matn_norm.split()) >= 3 and len(content_tokens(matn_norm)) >= 2:
                            ntype: NarrationType = (
                                "qudsi" if QUDSI_RE.search(matn_norm) else "marfu"
                            )
                            items.append(
                                self.make_item(
                                    hadith_num=num_str,
                                    vol=vol,
                                    page_num=page_num,
                                    chapter_ar=chapter_ar,
                                    sahabi_name=sahabi,
                                    matn_original=matn_orig,
                                    grade_tier="sahih",
                                    grade_authenticated_by="البخاري",
                                    grade_note_ar="صحيح (صحيح البخاري)",
                                    narration_type=ntype,
                                    raw_footnote=footnote_html,
                                )
                            )
                        continue

                    tarjamah_res = self._classify_tarjamah_narration(chunk, cleaned_c)
                    if tarjamah_res is not None:
                        ntype, speaker, matn_orig, grade_note = tarjamah_res
                        t_grade: GradeTier = "unknown" if (ntype == "muallaq" and "صيغة التمريض" in grade_note) else "sahih"
                        t_auth = "" if t_grade == "unknown" else "البخاري"
                        items.append(
                            self.make_item(
                                hadith_num=None,
                                vol=vol,
                                page_num=page_num,
                                chapter_ar=chapter_ar,
                                sahabi_name=_sanitize_sahabi(speaker),
                                matn_original=matn_orig,
                                grade_tier=t_grade,
                                grade_authenticated_by=t_auth,
                                grade_note_ar=grade_note,
                                narration_type=ntype,
                                raw_footnote=footnote_html,
                            )
                        )

        return items
