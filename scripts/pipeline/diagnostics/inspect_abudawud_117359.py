"""Comprehensive in-RAM structural diagnostic for Sunan Abi Dawud (turath_id=117359).

Runs completely locally in RAM without printing raw book dumps to stdout.
Produces exact verified metrics for the A2 Structure Report:
  docs/reports/structure/03_117359_abudawud_structure_report.md
"""
from __future__ import annotations

import html
import json
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RAW_PATH = ROOT / "data" / "raw" / "117359.json"
META_PATH = ROOT / "data" / "raw" / "117359.meta.json"

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
TASHKEEL_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
DOT_FILLER_RE = re.compile(r"(?m)^\s*(?:\.\s*){4,}\s*$")
FN_TYPO_RE = re.compile(
    r"(?m)^\s*(?:\(\^([٠-٩0-9]+)\)|(?:\(([٠-٩0-9]{1,2})\)|\(([١1])[١1])"
    r"(?=\s+(?:إسناد|حديث|رجاله|صحيح|حسن|ضعيف|أثر|موقوف|مرسل|قوله|قال|في |مقالة|هذا )))"
)
BODY_CARET_RE = re.compile(r"\(\^([٠-٩0-9]+)\)")


def to_ascii(s: str) -> str:
    return s.translate(AR_DIGITS)


def strip_tash(s: str) -> str:
    return TASHKEEL_RE.sub("", s)


def norm(s: str) -> str:
    s = strip_tash(s)
    return (
        s.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ٱ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
    )


def split_risalah_page(raw_text: str) -> tuple[str, str, str]:
    """Split a Dar al-Risalah page into (body, footnote, sep_kind)."""
    text = html.unescape(raw_text)
    m_under = re.search(r"\n\s*_{6,}\s*\n", text)
    if m_under:
        return text[: m_under.start()], text[m_under.end() :], "underscores"
    # Fallback: <hr> tags — only treat the LAST <hr> as footnote sep if what follows is footnote-like
    hrs = list(re.finditer(r"<hr\s*/?>", text, flags=re.IGNORECASE))
    if hrs:
        last_hr = hrs[-1]
        after = text[last_hr.end() :].strip()
        if after and not re.match(r"^<span\b", after, flags=re.IGNORECASE):
            body = re.sub(r"<hr\s*/?>", "\n", text[: last_hr.start()], flags=re.IGNORECASE)
            return body, after, "hr"
        # Otherwise all <hr> were decorative rules
        return re.sub(r"<hr\s*/?>", "\n", text, flags=re.IGNORECASE), "", "hr_body_only"
    return text, "", "none"


def is_volume_cover_page(page_num: int, vol: str, body: str) -> bool:
    if vol == "مقدمة":
        return True
    if page_num > 4:
        return False
    b = norm(re.sub(r"<span[^>]*>.*?</span>", "", body, flags=re.DOTALL)).strip()
    if not b:
        return True
    if any(k in b for k in ("حقوق الطبع محفوظه", "دار الرساله العالميه", "يمنع طبع هذا الكتاب")):
        return True
    if "تصنيف" in b and "سليمان بن الاشعث" in b:
        return True
    if b == "بسم الله الرحمن الرحيم":
        return True
    if re.match(r"^سنن ابي داود\s*\([٠-٩0-9]+\)$", b):
        return True
    return False


def main() -> None:
    t0 = time.perf_counter()
    data = json.loads(RAW_PATH.read_text(encoding="utf-8"))
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    pages = data["pages"]
    m_meta = meta["meta"]
    idx = meta["indexes"]
    aps = int(m_meta["author_page_start"])  # 133 -> idx=132

    # 1. Volume distribution & cover pages
    vol_info: dict[str, dict] = {}
    vol_cover_pages: list[tuple[int, str, int]] = []
    dot_filler_pages: list[int] = []
    sep_counts = Counter()
    tag_counts = Counter()
    entity_counts = Counter()
    lig_counts = Counter()
    span_levels = Counter()

    for i, p in enumerate(pages):
        v = str(p["vol"])
        pg = int(p["page"])
        if v not in vol_info:
            vol_info[v] = {"count": 0, "first_idx": i, "last_idx": i, "first_pg": pg, "last_pg": pg}
        vol_info[v]["count"] += 1
        vol_info[v]["last_idx"] = i
        vol_info[v]["last_pg"] = pg

        raw = p["text"]
        for mt in re.finditer(r"<([a-zA-Z0-9_-]+)(?:\s[^>]*)?>", raw):
            tag_counts[mt.group(1)] += 1
        for me in re.finditer(r"&[a-zA-Z0-9#]+;", raw):
            entity_counts[me.group(0)] += 1
        for ml in re.finditer(r'data-level="([^"]+)"', raw):
            span_levels[ml.group(1)] += 1
        for ch in raw:
            o = ord(ch)
            if 0xFD3E <= o <= 0xFDFF:
                lig_counts[f"U+{o:04X}({ch})"] += 1

    # 2. Process author pages (idx >= aps - 1)
    fn_map: dict[tuple[int, int], str] = {}
    last_fn_key: tuple[int, int] | None = None
    eq_start_pages = 0
    eq_end_pages = 0
    no_marker_cont_pages = 0
    body_caret_total = 0
    body_caret_matched = 0
    author_content_pages = 0

    # For segmentation & numbering analysis
    # Track per-page body cleaned of title spans (preserving swallowed numbers!)
    stream_segments: list[tuple[int, str, int, str]] = []
    span_swallowed = []
    slash_entries = []
    unspanned_bab_count = 0
    all_raw_num_events = []  # (pnum, vol, pg, raw_num_str, sub_str, kind, line_head)

    for i in range(aps - 1, len(pages)):
        p = pages[i]
        v = str(p["vol"])
        pg = int(p["page"])
        body, fn_raw, sep_kind = split_risalah_page(p["text"])
        if is_volume_cover_page(pg, v, body):
            vol_cover_pages.append((i + 1, v, pg))
            continue

        author_content_pages += 1
        sep_counts[sep_kind] += 1

        if DOT_FILLER_RE.search(body):
            dot_filler_pages.append(i + 1)
            body = DOT_FILLER_RE.sub("", body)

        fn_s = fn_raw.strip()
        if fn_s:
            if fn_s.startswith("="):
                eq_start_pages += 1
            if fn_s.endswith("="):
                eq_end_pages += 1
            matches = list(FN_TYPO_RE.finditer(fn_s))
            if not matches:
                no_marker_cont_pages += 1
                if last_fn_key is not None:
                    fn_map[last_fn_key] += "\n" + fn_s.lstrip("=").rstrip("=").strip()
            else:
                prefix = fn_s[: matches[0].start()].strip()
                if prefix:
                    if not prefix.startswith("="):
                        no_marker_cont_pages += 1
                    if last_fn_key is not None:
                        fn_map[last_fn_key] += "\n" + prefix.lstrip("=").rstrip("=").strip()
                for mi, m in enumerate(matches):
                    mnum = int(to_ascii(m.group(1) or m.group(2) or m.group(3)))
                    start = m.end()
                    end = matches[mi + 1].start() if mi + 1 < len(matches) else len(fn_s)
                    chunk = fn_s[start:end].strip().rstrip("=").strip()
                    key = (i, mnum)
                    fn_map[key] = (fn_map[key] + "\n" + chunk) if key in fn_map else chunk
                    last_fn_key = key

        for bm in BODY_CARET_RE.finditer(body):
            body_caret_total += 1
            if (i, int(to_ascii(bm.group(1)))) in fn_map:
                body_caret_matched += 1

        # Fix span-swallowed numbers BEFORE stripping title spans
        for ms in re.finditer(r"([٠-٩0-9]+)</span>\s*([-–—])", body):
            span_swallowed.append((i + 1, to_ascii(ms.group(1))))
        body_fixed = re.sub(r"([٠-٩0-9]+)</span>\s*([-–—])", r"</span>\n\1 \2", body)
        body_nospan = re.sub(r"<span[^>]*>[^<]*</span>", "\n", body_fixed)
        # Also split inline hadith starts (e.g., `... (^١). ٢٤٤٤ - حدَّثنا`) onto new line!
        body_nospan = re.sub(
            r"([\.\)\"»؟!])\s+([٠-٩0-9]{1,5}\s*[-–—]\s*(?:حد|أخب|أنب|عن |قال |سمعت ))",
            r"\1\n\2",
            body_nospan,
        )

        # Scan all hadith number lines on this page
        for line in body_nospan.splitlines():
            ls = line.strip()
            if not ls:
                continue
            # Slash sub-number: ١٢٤٥/ ١ -
            m_sl = re.match(r"^([٠-٩0-9]+)\s*/\s*([٠-٩0-9]+)\s*[-–—]\s*(.*)$", ls)
            if m_sl:
                n1, n2, rest = to_ascii(m_sl.group(1)), to_ascii(m_sl.group(2)), m_sl.group(3)
                slash_entries.append((i + 1, n1, n2))
                all_raw_num_events.append((i + 1, v, pg, n1, n2, "slash", rest[:50]))
                continue
            # Standard dash number: ١٢٣ - ...
            m_std = re.match(r"^([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$", ls)
            if m_std:
                na, rest = to_ascii(m_std.group(1)), m_std.group(2)
                rn = norm(rest)
                if rn.startswith("باب ") or rn.startswith("باب:") or rn == "باب" or rn.startswith("كتاب "):
                    unspanned_bab_count += 1
                    continue
                all_raw_num_events.append((i + 1, v, pg, na, None, "dash", rest[:50]))
                continue
            # Missing-dash number before isnad starter: ٣٢٢٧ حدَّثنا ...
            m_nodash = re.match(r"^([٠-٩0-9]{1,5})\s+(.*)$", ls)
            if m_nodash:
                na, rest = to_ascii(m_nodash.group(1)), m_nodash.group(2)
                rn = norm(rest)
                if re.match(r"^(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|وحدثنا|سمعت|عن )", rn):
                    all_raw_num_events.append((i + 1, v, pg, na, None, "no_dash", rest[:50]))

        stream_segments.append((i, v, pg, body_nospan))

    # 3. Analyze numbering coverage & monotonic typo repair
    # Deduplicate slash base numbers when counting unique base numbers in 1..5274
    raw_int_events = [(idx_e, ev) for idx_e, ev in enumerate(all_raw_num_events)]
    repaired_typos = []
    # For non-slash events, check if ev[3] is out-of-sequence between prev and next!
    base_nums_seq = [int(ev[3]) for ev in all_raw_num_events]
    repaired_nums = list(base_nums_seq)
    for k in range(len(base_nums_seq)):
        ev = all_raw_num_events[k]
        if ev[4] is not None:  # slash sub-num
            continue
        cur = base_nums_seq[k]
        prev_n = repaired_nums[k - 1] if k > 0 else 0
        # find next non-slash number
        next_n = None
        for j in range(k + 1, min(len(base_nums_seq), k + 5)):
            if all_raw_num_events[j][4] is None:
                next_n = base_nums_seq[j]
                break
        if prev_n > 0 and next_n is not None and next_n == prev_n + 2 and cur != prev_n + 1:
            repaired_typos.append((ev[0], cur, prev_n + 1, ev[6][:45]))
            repaired_nums[k] = prev_n + 1

    cov_raw = {n for n in base_nums_seq if 1 <= n <= 5274}
    cov_rep = {n for n in repaired_nums if 1 <= n <= 5274}
    miss_after_repair = [n for n in range(1, 5275) if n not in cov_rep]

    # Check if any remaining missing numbers are explained by "تنبيه" or omitted in Arna'ut edition
    miss_details = []
    idx_nums = idx.get("numbers", {})
    for mn in miss_after_repair:
        pr = idx_nums.get(str(mn))
        # search footnotes near pr for Arabic digits of mn or "تنبيه"
        note = ""
        if pr:
            for pp in range(max(aps, pr - 1), min(len(pages), pr + 3)):
                t = html.unescape(pages[pp - 1]["text"])
                if "تنبيه" in t or "الطبعة الشامية" in t or "ترقيم" in t:
                    note = f"p{pp} has tanbih/edition note"
                    break
        miss_details.append((mn, pr, note))

    # 4. Classify all footnote blocks
    editorial_re = re.compile(
        r"^(?:مقاله ابي داود|مقالتا ابي داود|قول ابي داود|هذا التبويب|التبويب|قوله|المثبت من|"
        r"جاء في|زاد في|من قوله|كذا في|هكذا في|اي |اي:|سقط من|لم يرد في|وقع في|الزياده من|"
        r"تقدم |مضي |انظر |سياتي |قول المصنف|يعني |المراد |يريد |بضم |بفتح |بكسر |بتشديد |"
        r"ضبط |في الاصل|في المطبوع|في بعض|في روايه|في النسخ|في نسخه|كذا |هكذا |هذا الباب|"
        r"الترجمه|هذه الترجمه|هذه الزياده|الضمير|قال الخطابي|قال ابن الاثير|قال النووي|"
        r"قال ابن حجر|قال المنذري|قال الشارح|قال ابو عبيد|قال القاري|قال البغوي|قال الازهري|"
        r"وفي النهايه|في النهايه|النهايه|اللسان|لسان العرب|القاموس|ساقط من|ليس في|لم تقع|"
        r"تفسير|المعني|معناه|اصله|جمع |واحده |ومعني |والصواب|الصواب|تحرفت|تصحفت|مثبته في|"
        r"اثبتناه|اثبتناها|هذه الفقره|الجمله|ما بين المعقوفتين|ترجمه الباب|الرساله|"
        r"زاد ابن|الحق في نسخه|روايه |سلف تخريج|اخرجه |وهو في |اخرج |وكذا رواه )"
    )

    fn_cats = Counter()
    sahh_typo_count = 0
    for key, ftxt in fn_map.items():
        first_line = norm(ftxt.splitlines()[0].strip())
        first_sent = re.split(r"[\.\n]", norm(ftxt[:260]))[0].strip()
        if "اسناده صحح" in first_sent or "حديث صحح" in first_sent:
            sahh_typo_count += 1
        if editorial_re.match(first_line) and not re.match(r"^(?:في اسناده|في سنده)", first_line):
            fn_cats["editorial_or_lexical"] += 1
        elif re.match(r"^(?:اسناده صحيح|اسناده صحح|حديث صحيح|حديث صحح|صحيح لغيره|صحيح\b|اثر اسناده صحيح|اثر صحيح|المرفوع منه صحيح|اسناده قوي|اسناده جيد|اسناده علي شرط)", first_sent):
            fn_cats["verdict_sahih_family"] += 1
        elif re.match(r"^(?:اسناده حسن|حديث حسن|حسن لغيره|حسن\b|اثر حسن|اسناده محتمل للتحسين|محتمل للتحسين|اسناده صالح|صالح)", first_sent):
            fn_cats["verdict_hasan_family"] += 1
        elif first_sent.startswith("رجاله ثقات"):
            if any(w in first_sent for w in ("مرسل", "ارسال", "منقطع", "انقطاع", "معضل", "شاذ", "منكر", "معلول", "عله", "اضطراب", "مضطرب", "ضعيف", "اخطا", "وهم", "مدلس", "عنعنه", "خولف", "لم يثبت له سماع", "مختلف في سماعه")):
                fn_cats["verdict_rijal_thiqat_with_illa"] += 1
            elif any(w in first_sent for w in ("موقوف", "وقفه", "مقطوع")):
                fn_cats["verdict_rijal_thiqat_mawquf"] += 1
            else:
                fn_cats["verdict_rijal_thiqat_clean"] += 1
        elif re.match(r"^(?:اسناده ضعيف|ضعيف|اسناد ضعيف|حديث ضعيف|منكر|موضوع|شاذ|باطل|مرسل|اسناده منقطع|منقطع|معضل|مضطرب|معلول|اسناده لين|لا يصح|حديث منكر|حديث موضوع|في اسناده|في سنده)", first_sent):
            fn_cats["verdict_weak_family"] += 1
        elif any(w in first_sent for w in ("موقوف", "مقطوع", "وقفه", "اثر")):
            fn_cats["verdict_athar_or_mawquf"] += 1
        elif any(w in first_sent for w in ("كسابقه", "كسابقيه", "انظر ما قبله", "كالذي قبله")):
            fn_cats["verdict_cross_ref_prev"] += 1
        else:
            fn_cats["other_misc"] += 1

    # 5. Summary of Abu Dawud remarks & narration patterns
    qal_ad_total = 0
    qal_ad_grading = 0
    tahwil_total = 0
    qudsi_total = 0
    for _, _, _, b in stream_segments:
        bn = norm(b)
        for m in re.finditer(r"قال\s+ابو\s+داود\s*:", bn):
            qal_ad_total += 1
            snip = bn[m.start() : m.start() + 140]
            if re.search(r"(?:مرسل|منكر|ضعيف|ليس بالقوي|ليس بصحيح|اصح|غريب|موقوف|مقطوع|لم يسمع|باطل|شاذ|مضطرب|وهم|اخطا|منقطع|لا يصح|صحيح)", snip):
                qal_ad_grading += 1
        tahwil_total += len(re.findall(r"(?:^|[\s،\.\(\-\[])ح(?:$|[\s،\.\)\-\]])", bn))
        if re.search(r"(?:قال الله تعالي|قال الله عز وجل|قال الله تبارك|يقول الله|عن ربه)", bn):
            qudsi_total += 1

    elapsed = time.perf_counter() - t0
    print(f"=== ABU DAWUD 117359 DIAGNOSTIC SUMMARY ({elapsed:.2f}s) ===")
    print(f"Total pages={len(pages)} | Intro(non_author)={aps-1} | Vol covers skipped={len(vol_cover_pages)} | Author content pages={author_content_pages}")
    print(f"Dot-filler pages (`. . . .`): {len(dot_filler_pages)} -> sample {dot_filler_pages[:10]}")
    print("Volumes:")
    for v, s in vol_info.items():
        print(f"  vol={v}: count={s['count']}, idx={s['first_idx']}..{s['last_idx']}, pg={s['first_pg']}..{s['last_pg']}")
    print("Tags:", tag_counts.most_common(10), "| Entities:", entity_counts.most_common(10))
    print("Span data-levels:", span_levels.most_common(10))
    print("Top ligatures:", lig_counts.most_common(15))
    print(f"Headings (meta): {len(idx['headings'])} | levels={Counter(h['level'] for h in idx['headings'])}")
    print(f"Separators on author pages: {dict(sep_counts)}")
    print(f"Footnote stitching: total_blocks={len(fn_map)}, eq_start={eq_start_pages}, eq_end={eq_end_pages}, no_marker_cont={no_marker_cont_pages}")
    print(f"Body (^N) match: {body_caret_matched}/{body_caret_total} ({body_caret_matched/max(1,body_caret_total)*100:.2f}%)")
    print(f"Numbering events: total={len(all_raw_num_events)} (dash={sum(1 for e in all_raw_num_events if e[5]=='dash')}, no_dash={sum(1 for e in all_raw_num_events if e[5]=='no_dash')}, slash={len(slash_entries)}, span_swallowed={len(span_swallowed)}, unspanned_bab={unspanned_bab_count})")
    print(f"Unique slash base numbers: {len({e[1] for e in slash_entries})} -> {sorted({int(e[1]) for e in slash_entries})}")
    print(f"Monotonic typo repairs: {len(repaired_typos)}")
    for rt in repaired_typos:
        print(f"  p{rt[0]}: printed {rt[1]} -> repaired {rt[2]} | {rt[3]}")
    print(f"Coverage 1..5274: raw={len(cov_raw)}/5274 ({len(cov_raw)/5274*100:.2f}%) | after_typo_repair={len(cov_rep)}/5274 ({len(cov_rep)/5274*100:.2f}%) | remaining_missing={len(miss_after_repair)}")
    print("Remaining missing details:", miss_details)
    print(f"Footnote block classification (sahh_typo_count={sahh_typo_count}):")
    for k, v in fn_cats.most_common():
        print(f"  {k:35s}: {v}")
    print(f"Abu Dawud remarks: total={qal_ad_total}, with_grading_ilal={qal_ad_grading} | Tahwil(ح)={tahwil_total} | Qudsi_pages={qudsi_total}")


if __name__ == "__main__":
    main()
