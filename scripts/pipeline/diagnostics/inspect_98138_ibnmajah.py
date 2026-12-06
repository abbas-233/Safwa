"""Comprehensive in-RAM structural diagnostic for Sunan Ibn Majah (turath_id=98138).

Runs completely locally in RAM without printing raw book dumps to stdout.
Produces exact verified metrics for the A2 Structure Report:
  docs/reports/structure/06_98138_ibnmajah_structure_report.md
"""
from __future__ import annotations

from collections import Counter
import html
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.pipeline.parsers.p_risalah_base import (  # noqa: E402
    _norm_ar_fast,
    split_risalah_page,
    stitch_risalah_footnotes,
)

RAW_PATH = ROOT / "data" / "raw" / "98138.json"
META_PATH = ROOT / "data" / "raw" / "98138.meta.json"

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
TASHKEEL_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
DOT_FILLER_RE = re.compile(r"(?m)^\s*(?:[\.…]\s*){4,}\s*$")
QURAN_BLOCK_RE = re.compile(r"﴿[^﴾]*﴾")
INLINE_HADITH_SPLIT_RE = re.compile(
    r"([\.\)\"»؟!])\s+((?:\*\s*)?[٠-٩0-9]{1,5}\s*[-–—]\s*"
    r"(?:\[?\s*ق[\u064B-\u065F]*ال|ح[\u064B-\u065F]*د[\u064B-\u065F]*ث|"
    r"أ[\u064B-\u065F]*خ[\u064B-\u065F]*ب|أ[\u064B-\u065F]*ن[\u064B-\u065F]*ب|"
    r"ع[\u064B-\u065F]*ن\s|س[\u064B-\u065F]*م[\u064B-\u065F]*ع[\u064B-\u065F]*ت\s|"
    r"\(\s*م\s*\)))"
)


def to_ascii(s: str) -> str:
    return s.translate(AR_DIGITS)


def strip_tash(s: str) -> str:
    return TASHKEEL_RE.sub("", s)


def norm(s: str) -> str:
    return (
        strip_tash(s)
        .replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ٱ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
    )


def is_ibnmajah_cover_page(vol: str, page_num: int, body: str) -> bool:
    if vol == "مقدمة":
        return True
    if page_num > 4:
        return False
    b = norm(re.sub(r"<span\b[^>]*>.*?</span>", "", body, flags=re.S | re.I)).strip()
    if not b:
        return True
    if any(
        k in b
        for k in (
            "حقوق الطبع محفوظه",
            "جميع الحقوق محفوظه",
            "دار الرساله العالميه",
            "يمنع طبع هذا الكتاب",
        )
    ):
        return True
    if "تصنيف" in b and ("الامام" in b or "الحافظ" in b):
        return True
    if b == "بسم الله الرحمن الرحيم":
        return True
    if re.match(r"^السنن\s*\([٠-٩0-9]+\)$", b):
        return True
    return False


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.perf_counter()
    data = json.loads(RAW_PATH.read_text(encoding="utf-8"))
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    pages = data["pages"]
    idx = meta["indexes"]

    vol_info: dict[str, dict[str, int]] = {}
    tag_counts: Counter[str] = Counter()
    entity_counts: Counter[str] = Counter()
    lig_counts: Counter[str] = Counter()
    span_levels: Counter[str] = Counter()
    span_no_level_count = 0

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
        for ms in re.finditer(r"<span\b([^>]*)>", raw, re.I):
            ml = re.search(r'data-level="([^"]+)"', ms.group(1))
            if ml:
                span_levels[ml.group(1)] += 1
            elif v != "مقدمة":
                span_no_level_count += 1
        for ch in raw:
            o = ord(ch)
            if 0xFD3E <= o <= 0xFDFF:
                lig_counts[f"U+{o:04X}({ch})"] += 1

    # Process author content pages (vols 1..5, excluding intro & volume covers)
    vol_cover_pages: list[tuple[int, str, int]] = []
    dot_filler_pages: list[int] = []
    colophon_pages: list[int] = []
    sep_counts: Counter[str] = Counter()
    fn_stream: list[tuple[int, str]] = []
    content_pages: list[tuple[int, str, int, str]] = []

    for i, p in enumerate(pages):
        v = str(p["vol"])
        pg = int(p["page"])
        if v == "مقدمة":
            continue
        raw_unesc = html.unescape(p["text"])
        has_under = bool(re.search(r"\n\s*_{5,}\s*(?:\n|$)", raw_unesc))
        has_hr = "<hr" in raw_unesc.lower()
        body, fn_raw = split_risalah_page(p["text"])
        if is_ibnmajah_cover_page(v, pg, body):
            vol_cover_pages.append((i + 1, v, pg))
            continue

        if has_under:
            sep_counts["underscores"] += 1
        elif has_hr and fn_raw:
            sep_counts["hr"] += 1
        else:
            sep_counts["none"] += 1

        if DOT_FILLER_RE.search(re.split(r"\n\s*_{5,}\s*(?:\n|$)", raw_unesc, maxsplit=1)[0]):
            dot_filler_pages.append(i + 1)

        if "تم الجزء" in norm(body):
            colophon_pages.append(i + 1)

        fn_stream.append((i + 1, fn_raw))
        content_pages.append((i + 1, v, pg, body))

    # Stitch footnotes
    fn_map = stitch_risalah_footnotes(fn_stream, marker_style="paren")
    eq_start = sum(1 for _, f in fn_stream if f.strip().lstrip("\u064B-\u065F").startswith("="))
    eq_end = sum(1 for _, f in fn_stream if f.strip().endswith("="))
    no_marker_cont = sum(
        1 for _, f in fn_stream if f.strip() and not re.match(r"^\s*\([٠-٩0-9]{1,2}\)", f.strip())
    )

    # Check body (N) matching OUTSIDE Quranic ﴿...﴾ blocks
    body_paren_total = 0
    body_paren_matched = 0
    referenced_fn_keys: set[tuple[int, int]] = set()
    quran_paren_count = 0

    # Numbering & structural events
    num_events: list[tuple[int, str, int, int, str | None, str, str]] = []
    inline_split_count = 0
    unspanned_bab = 0
    newline_before_sahabi = 0
    tahwil_count = 0
    qal_ibnmajah_count = 0
    qal_abuhasan_count = 0
    qudsi_pages = 0

    for pidx, v, pg, body in content_pages:
        for qm in QURAN_BLOCK_RE.finditer(body):
            if re.search(r"\([٠-٩0-9]{1,3}\)", qm.group(0)):
                quran_paren_count += 1
        body_no_q = QURAN_BLOCK_RE.sub(" ", body)
        for bm in re.finditer(r"\(([٠-٩0-9]{1,2})\)", body_no_q):
            n = int(to_ascii(bm.group(1)))
            body_paren_total += 1
            if (pidx, n) in fn_map:
                body_paren_matched += 1
                referenced_fn_keys.add((pidx, n))

        # Strip title spans & volume colophons
        b = re.sub(r"<span\b[^>]*>.*?</span>", "\n", body, flags=re.S | re.I)
        b = re.sub(r"(?m)^\s*\*\s*\*\s*\*\s*$", "", b)
        b = re.sub(r"(?ms)^\s*تم\s+الجزء\s+.*$", "", b)

        inline_split_count += len(INLINE_HADITH_SPLIT_RE.findall(b))
        b = INLINE_HADITH_SPLIT_RE.sub(r"\1\n\2", b)

        bn = norm(b)
        tahwil_count += len(re.findall(r"(?:^|[\s،\.\(\-\[])ح(?:$|[\s،\.\)\-\]])", bn))
        qal_ibnmajah_count += len(
            re.findall(r"(?:^|[\s\.\!\؟\"»\)])و?\s*قال\s+(?:ابن\s+ماج[ةه]|ابو\s+عبد\s+الله(?:\s+[^\n:]{0,20})?)\s*:", bn)
        )
        qal_abuhasan_count += len(
            re.findall(r"(?:^|[\s\.\!\؟\"»\)\[])و?\s*قال\s+ابو\s+الحسن(?:\s+[^\n:]{0,25})?\s*[\]\(\d\s]*:", bn)
        )
        if re.search(r"(?:قال الله تعالي|قال الله عز وجل|يقول الله|عن ربه|يرويه عن ربه)", bn):
            qudsi_pages += 1

        lines = [ln.strip() for ln in b.splitlines() if ln.strip()]
        for li, raw_ls in enumerate(lines):
            # Detect #1293 unnumbered top-of-page start on p904
            if pidx == 904 and li == 0 and norm(raw_ls).startswith("حدثنا محمد بن يحيي"):
                num_events.append((pidx, v, pg, 1293, None, "unnumbered_recovered", raw_ls[:50]))
                continue

            ls = re.sub(r"^[\u064B-\u065F\u0670]+([٠-٩0-9])", r"\1", raw_ls)
            # Optional stray leading punctuation ('-١٨٤٠ -', '،٤١٤٢ -') or Zawa'id asterisk ('* ٧٤ -')
            m_star = re.match(r"^\*\s*([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$", ls)
            if m_star:
                num_events.append(
                    (pidx, v, pg, int(to_ascii(m_star.group(1))), None, "star_qattan", m_star.group(2)[:50])
                )
                continue
            m_punct = re.match(r"^[-–—،,]\s*([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$", ls)
            if m_punct:
                num_events.append(
                    (pidx, v, pg, int(to_ascii(m_punct.group(1))), None, "stray_punct", m_punct.group(2)[:50])
                )
                continue
            m_sl = re.match(r"^([٠-٩0-9]{1,5})\s*/\s*([٠-٩0-9]{1,2})\s*[-–—]\s*(.*)$", ls)
            if m_sl:
                num_events.append(
                    (
                        pidx,
                        v,
                        pg,
                        int(to_ascii(m_sl.group(1))),
                        f"/{to_ascii(m_sl.group(2))}",
                        "slash",
                        m_sl.group(3)[:50],
                    )
                )
                continue
            m_m = re.match(r"^([٠-٩0-9]{1,5})\s*[\(\s]*(م)[\)\s]*[-–—]\s*(.*)$", ls)
            if m_m:
                num_events.append(
                    (pidx, v, pg, int(to_ascii(m_m.group(1))), " (م)", "marginal", m_m.group(3)[:50])
                )
                continue
            m_dash = re.match(r"^([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$", ls)
            if m_dash:
                rest = m_dash.group(2).strip()
                rn = norm(rest)
                if re.match(r"^(?:باب\b|كتاب\b|ابواب\b)", rn):
                    unspanned_bab += 1
                    continue
                sub = None
                kind = "dash"
                if re.match(r"^\(\s*م\s*\)\s*", rest):
                    sub = " (م)"
                    kind = "marginal_after_dash"
                    rest = re.sub(r"^\(\s*م\s*\)\s*", "", rest)
                num_events.append((pidx, v, pg, int(to_ascii(m_dash.group(1))), sub, kind, rest[:50]))
                if li + 1 < len(lines):
                    nxt_n = norm(lines[li + 1])
                    if re.match(r"^(?:عن|ان|انه سمع|سمعت|قال|قالت|حدثن|اخبرن)\s+", nxt_n):
                        newline_before_sahabi += 1

    # Monotonic typo repair on non-sub numbers
    repaired_nums = [ev[3] for ev in num_events]
    repaired_typos: list[tuple[int, int, int, str]] = []
    for k, ev in enumerate(num_events):
        if ev[4] is not None:
            continue
        cur = repaired_nums[k]
        prev_n = repaired_nums[k - 1] if k > 0 else 0
        nxt_n = None
        for j in range(k + 1, min(len(num_events), k + 5)):
            if num_events[j][4] is None:
                nxt_n = repaired_nums[j]
                break
        if prev_n > 0 and nxt_n is not None and nxt_n == prev_n + 2 and cur != prev_n + 1:
            repaired_typos.append((ev[0], cur, prev_n + 1, ev[6]))
            repaired_nums[k] = prev_n + 1

    cov_raw = {ev[3] for ev in num_events if 1 <= ev[3] <= 4341}
    cov_rep = {n for n in repaired_nums if 1 <= n <= 4341}
    missing_final = [n for n in range(1, 4342) if n not in cov_rep]

    # Classify footnote blocks
    fn_cats: Counter[str] = Counter()
    editorial_re = re.compile(
        r"^(?:في\s*\([ذسمأبجدهـص]\)|في\s+اصولنا|في\s+الاصول|في\s+النس[خغ]|في\s+بعض|في\s+المطبوع|"
        r"هكذا\s+في|هذا\s+العنوان|العنوان|ما\s+بين\s+الحاصرتين|لفظ[ةه]?\s+\"|قوله|"
        r"تصحف|تحرف|سقط|لم\s+يرد|زياد[ةه]\s+|المثبت\s+من|اثبتناه|هذه\s+الترجمه|"
        r"في\s+الاصل|في\s+هامش|علي\s+هامش|الزياده|اي\s*:|اي\s+|بفتح|بضم|بكسر|بتشديد|"
        r"قال\s+(?:الخطابي|النووي|السندي|ابن\s+الاثير|ابو\s+عبيد|الحافظ|ابن\s+حجر|البغوي|الازهري|الجوهري|القاري|السيوطي)|"
        r"في\s+النهايه|سلف\s+|تقدم\s+|مضي\s+|انظر|سياتي|زيد\s+هنا|اقحم\s+|"
        r"هذا\s+(?:الاثر|الاسناد|الخبر|من\s+زوائد|من\s+زرائد|الحديث\s+من\s+زوائد|الحديث\s+من\s+المطبوع)|"
        r"اسناد\s+[^\.\n]{2,35}(?:لم\s+يرد|ليس\s+في)|طريق\s+[^\.\n]{2,35}(?:ليس\s+في|لم\s+يرد)|"
        r"بعد\s+هذا\s+في|ننبيه|تنبيه|كلمه\s+\"|الضمير|يعني|المراد|ضبط|وقع\s+في|جاء\s+في|زاد\s+في|"
        r"قول\s+(?:ابي\s+عبد\s+الله|ابن\s+ماجه)|هو\s+[^\.\n]{2,35}:|وهو\s+)"
    )
    ocr_typo_hits = 0
    for ftxt in fn_map.values():
        f_raw_n = norm(ftxt[:140])
        if re.search(r"\b(?:ضجف|ضدف|اساده|صيحح|ثقاث|حيث صحيح|اسناده تالف|تألف|اسناده صحح|اسناده ضيف|اسناده ضعف\b)", f_raw_n):
            ocr_typo_hits += 1
        first_line = _norm_ar_fast(ftxt.splitlines()[0].strip())
        first_sent = re.split(r"(?:(?<!\.)\.(?!\.)|\n)", _norm_ar_fast(ftxt[:260]))[0].strip()
        if editorial_re.match(first_line) and not re.match(r"^(?:في اسناده|في سنده)", first_line):
            fn_cats["editorial_or_manuscript"] += 1
        elif re.match(
            r"^(?:اسناده صحيح|اسناده من جهه [^\.]{2,30} صحيح|اسناد حديث [^\.]{2,30} صحيح|حديث صحيح|حيث صحيح|"
            r"اساده صحيح|حديث صيحح|متن الحديث صحيح|اصل الحديث صحيح|صحيح لغيره|صحيح بما قبله|صحيح\b|"
            r"المرفوع منه[^\.]*صحيح|القطعه الاولي منه صحيحه|اسناده قوي|اسناد قوي|اسناده جيد|اثر صحيح|اثر اسناده صحيح)",
            first_sent,
        ):
            fn_cats["verdict_sahih_family"] += 1
        elif re.match(
            r"^(?:اسناده حسن|اسناد [^\.]{2,30} حسن|حديث حسن|متن الحديث حسن|حسن لغيره|حسن\b|"
            r"حديث محتمل لتحسين|اسناده محتمل للتحسين|محتمل للتحسين|رجاله لا باس بهم|اسناده صالح)",
            first_sent,
        ):
            fn_cats["verdict_hasan_family"] += 1
        elif re.match(r"^(?:رجاله ثقات|رجال اسناده ثقات|رجاله ثقاث|حديث [^\.]{2,25} رجاله ثقات)", first_sent):
            fn_cats["verdict_rijal_thiqat"] += 1
        elif re.match(
            r"^(?:اسناده ضعيف|اسناده ضجف|اسناده ضدف|اسناده ضعف\b|اسناده تالف|اسناده تألف|اسناده شديد الضعف|"
            r"ضعيف|حديث ضعيف|حديث معل|منكر|موضوع|شاذ|باطل|مرسل|منقطع|معضل|مضطرب|معلول|اسناده لين|لا يصح|في اسناده)",
            first_sent,
        ):
            fn_cats["verdict_weak_or_talif_family"] += 1
        elif any(w in first_sent for w in ("كسابقه", "كسابقيه", "انظر ما قبله", "كالذي قبله")):
            fn_cats["verdict_cross_ref_prev"] += 1
        else:
            fn_cats["other_misc_or_lexical"] += 1

    elapsed = time.perf_counter() - t0
    print(f"=== IBN MAJAH 98138 DIAGNOSTIC SUMMARY ({elapsed:.2f}s) ===")
    print(
        f"Total pages={len(pages)} | Intro(vol='مقدمة')={vol_info['مقدمة']['count']} | "
        f"Vol covers skipped={len(vol_cover_pages)} | Author content pages={len(content_pages)}"
    )
    print(f"Dot-filler pages={len(dot_filler_pages)} | Colophon pages={colophon_pages}")
    print("Volumes:")
    for v, s in vol_info.items():
        print(f"  vol={v}: count={s['count']}, idx={s['first_idx']}..{s['last_idx']}, pg={s['first_pg']}..{s['last_pg']}")
    print("Tags:", tag_counts.most_common(10), "| Entities:", entity_counts.most_common(10))
    print(f"Span levels: {span_levels.most_common(10)} | content spans missing data-level={span_no_level_count}")
    print("Top ligatures:", lig_counts.most_common(16))
    print(f"Headings (meta): {len(idx['headings'])} | levels={Counter(h['level'] for h in idx['headings'])}")
    print(f"Separators on content pages: {dict(sep_counts)}")
    print(
        f"Footnote stitching: total_blocks={len(fn_map)}, eq_start={eq_start}, eq_end={eq_end}, "
        f"no_marker_cont={no_marker_cont}"
    )
    print(
        f"Body (N) outside Quran ﴿...﴾: matched={body_paren_matched}/{body_paren_total} "
        f"({body_paren_matched / max(1, body_paren_total) * 100:.2f}%) | "
        f"referenced_fn={len(referenced_fn_keys)}/{len(fn_map)} | quran_paren_blocks={quran_paren_count}"
    )
    print(
        f"Numbering events: total={len(num_events)} | kinds={dict(Counter(e[5] for e in num_events))} | "
        f"inline_splits={inline_split_count} | unspanned_bab={unspanned_bab}"
    )
    print(f"Monotonic typo repairs ({len(repaired_typos)}): {repaired_typos}")
    print(
        f"Coverage 1..4341: raw={len(cov_raw)}/4341 ({len(cov_raw)/4341*100:.2f}%) | "
        f"after_repair={len(cov_rep)}/4341 ({len(cov_rep)/4341*100:.2f}%) | missing={missing_final}"
    )
    print(f"Footnote categories (ocr_typo_or_talif_hits={ocr_typo_hits}):")
    for k, v in fn_cats.most_common():
        print(f"  {k:32s}: {v}")
    print(
        f"Newline-before-sahabi={newline_before_sahabi}/{len(num_events)} "
        f"({newline_before_sahabi/max(1,len(num_events))*100:.1f}%) | "
        f"Tahwil(ح)={tahwil_count} | IbnMajah remarks={qal_ibnmajah_count} | "
        f"AbuHasan Qattan={qal_abuhasan_count} | Qudsi_pages={qudsi_pages}"
    )


if __name__ == "__main__":
    main()
