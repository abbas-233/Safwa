from __future__ import annotations

from collections import Counter
import re

from scripts.pipeline.base_parser import BaseBookParser, parse_arabic_int, split_page_footnote
from scripts.pipeline.common_arabic import clean_raw_markup, strip_diacritics


class _BukhariProbe(BaseBookParser):
    book_id = 1681

    def parse(self) -> list:  # pragma: no cover
        return []


NUM_START_RE = re.compile(r"(?:^|\n)\s*([٠-٩0-9]{1,5})\s*[-–—]\s*")
COMPOUND_NUM_RE = re.compile(r"(?:^|\n)\s*([٠-٩0-9]{1,5})\s*[،,/]\s*([٠-٩0-9]{1,5})\s*[-–—]")
PAREN_NUM_RE = re.compile(r"(?:^|\n)\s*[\(\[]\s*([٠-٩0-9]{1,5})\s*[\)\]]\s*[-–—]?")
TITLE_SPAN_RE = re.compile(r'<span\s+data-type="title"[^>]*>(.*?)</span>', re.DOTALL | re.IGNORECASE)
HADEETH_TAG_RE = re.compile(r"<hadeeth-(\d+)>", re.IGNORECASE)
MAN_TAG_RE = re.compile(r'<a\s+href="inr://man-(\d+)"[^>]*>(.*?)</a>', re.DOTALL | re.IGNORECASE)
TAHWIL_LOOSE_RE = re.compile(r"(?:^|\s)ح(?:\s|[:،.])")
ISNAD_START_RE = re.compile(
    r"^(?:حَدَّثَنَا|حَدَّثَنِي|أَخْبَرَنَا|أَخْبَرَنِي|حَدَّثَنا|حدثنا|حدثني|أخبرنا|أخبرني|قَالَ حَدَّثَنَا)"
)


def main() -> None:
    probe = _BukhariProbe()
    pages = list(probe.iter_author_pages(skip_non_author=True))
    print(f"Author pages: {len(pages)} | non_author skipped: {len(probe.non_author_pages)} | expected_max: {probe.expected_hadith_count}")

    nums_found: list[int] = []
    compound_samples: list[str] = []
    paren_samples: list[str] = []
    footnote_samples: list[str] = []
    multi_hadith_pages = 0
    continuation_pages = 0
    title_only_pages = 0
    tahwil_count = 0
    tahwil_samples: list[str] = []
    hadeeth_tag_counts = Counter()
    unnumbered_tarajim_with_qala = 0
    tarajim_samples: list[str] = []
    no_hadeeth_tag_samples: list[str] = []
    multi_hadeeth_tag_samples: list[str] = []
    num_with_hadeeth_tag = 0
    num_with_man_tag = 0
    total_blocks = 0

    for idx1, vol, pnum, text, ch in pages:
        body, fn = split_page_footnote(text)
        if fn and len(footnote_samples) < 4:
            footnote_samples.append(f"p{idx1}(v{vol}/p{pnum}): {clean_raw_markup(fn, preserve_newlines=False)[:120]}")

        body_no_titles = TITLE_SPAN_RE.sub("", body).strip()
        if not body_no_titles:
            title_only_pages += 1
            continue

        for m in COMPOUND_NUM_RE.finditer(body):
            if len(compound_samples) < 5:
                compound_samples.append(f"p{idx1}: {clean_raw_markup(body[m.start():m.start()+90], preserve_newlines=False)}")
        for m in PAREN_NUM_RE.finditer(body):
            if len(paren_samples) < 5:
                paren_samples.append(f"p{idx1}: {clean_raw_markup(body[m.start():m.start()+90], preserve_newlines=False)}")

        matches = list(NUM_START_RE.finditer(body))
        if len(matches) > 1:
            multi_hadith_pages += 1
        if not matches:
            # Check if continuation or unnumbered tarjamah/muallaq
            stripped = strip_diacritics(clean_raw_markup(body_no_titles, preserve_newlines=False))
            if re.search(r"^(?:وقال|ويذكر عن|وروى|قال |عن )", stripped):
                unnumbered_tarajim_with_qala += 1
                if len(tarajim_samples) < 5:
                    tarajim_samples.append(f"p{idx1}({ch[:40]}): {clean_raw_markup(body_no_titles, preserve_newlines=False)[:130]}")
            else:
                continuation_pages += 1
            continue

        # Inspect text before first numbered hadith on page (could be continuation or tarjamah/muallaq)
        pre = TITLE_SPAN_RE.sub("", body[: matches[0].start()]).strip()
        if pre:
            stripped_pre = strip_diacritics(clean_raw_markup(pre, preserve_newlines=False))
            if re.search(r"(?:^|\n)\s*(?:وقال|ويذكر عن|قال )", stripped_pre):
                unnumbered_tarajim_with_qala += 1
                if len(tarajim_samples) < 5:
                    tarajim_samples.append(f"p{idx1}[pre]: {clean_raw_markup(pre, preserve_newlines=False)[:130]}")

        for i, m in enumerate(matches):
            nval = parse_arabic_int(m.group(1))
            if nval is not None:
                nums_found.append(nval)
            end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
            block = body[m.end() : end]
            total_blocks += 1

            htags = HADEETH_TAG_RE.findall(block)
            mtags = MAN_TAG_RE.findall(block)
            hadeeth_tag_counts[len(htags)] += 1
            if htags:
                num_with_hadeeth_tag += 1
                if len(htags) > 1 and len(multi_hadeeth_tag_samples) < 3:
                    multi_hadeeth_tag_samples.append(f"#{nval} ({len(htags)} tags): {block[:160].replace(chr(10), ' ')}")
            else:
                if len(no_hadeeth_tag_samples) < 5:
                    no_hadeeth_tag_samples.append(f"#{nval}(p{idx1}): {clean_raw_markup(block, preserve_newlines=False)[:140]}")
            if mtags:
                num_with_man_tag += 1

            stripped_block = strip_diacritics(clean_raw_markup(block, preserve_newlines=False))
            if TAHWIL_LOOSE_RE.search(stripped_block[:350]):
                tahwil_count += 1
                if len(tahwil_samples) < 4:
                    tahwil_samples.append(f"#{nval}: {clean_raw_markup(block, preserve_newlines=False)[:140]}")

    num_set = set(nums_found)
    expected_set = set(range(1, (probe.expected_hadith_count or 7563) + 1))
    missing = sorted(expected_set - num_set)
    dups = [k for k, v in Counter(nums_found).items() if v > 1]

    print(f"Numbered starts found: {len(nums_found)} | unique: {len(num_set)} | min..max: {min(nums_found)}..{max(nums_found)}")
    print(f"Missing from 1..7563: {len(missing)} (first 20: {missing[:20]})")
    print(f"Duplicate numbers: {len(dups)} (first 15: {dups[:15]})")
    print(f"Pages: multi_hadith={multi_hadith_pages} | title_only={title_only_pages} | cont_or_other={continuation_pages} | tarajim_qala={unnumbered_tarajim_with_qala}")
    print(f"Blocks: total={total_blocks} | with_<hadeeth>={num_with_hadeeth_tag} ({num_with_hadeeth_tag/total_blocks:.1%}) | with_<a man>={num_with_man_tag} ({num_with_man_tag/total_blocks:.1%})")
    print(f"<hadeeth-N> count distribution (top 6): {hadeeth_tag_counts.most_common(6)}")
    print(f"Tahwil loose hits: {tahwil_count}")
    print("--- Compound num samples ---", *compound_samples, sep="\n  ")
    print("--- Footnote samples ---", *footnote_samples, sep="\n  ")
    print("--- No <hadeeth> tag samples ---", *no_hadeeth_tag_samples, sep="\n  ")
    print("--- Multi <hadeeth> tag samples ---", *multi_hadeeth_tag_samples, sep="\n  ")
    print("--- Tarajim/Muallaq samples ---", *tarajim_samples, sep="\n  ")
    print("--- Tahwil samples ---", *tahwil_samples, sep="\n  ")


if __name__ == "__main__":
    main()
