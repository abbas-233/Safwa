"""Comprehensive in-RAM structural diagnostic for Jami' al-Tirmidhi (turath_id=1363, rank 04).

Runs completely locally in RAM without printing raw book dumps to stdout.
Produces exact verified metrics for the A2 Structure Report:
  docs/reports/structure/04_1363_tirmidhi_structure_report.md
"""
from __future__ import annotations

from collections import Counter, defaultdict
import html
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.pipeline.parsers.p_risalah_base import (
    classify_arnaut_verdict,
    split_risalah_page,
    stitch_risalah_footnotes,
)

RAW_PATH = ROOT / "data" / "raw" / "1363.json"
META_PATH = ROOT / "data" / "raw" / "1363.meta.json"

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
TASHKEEL_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
UNDERSCORE_RE = re.compile(r"\n\s*_{5,}\s*(?:\n|$)")
DOT_FILLER_RE = re.compile(r"(?m)^\s*(?:[\.…]\s*){4,}\s*$")
TITLE_SPAN_RE = re.compile(
    r'<span\s+data-type="title"[^>]*>.*?</span>(?:\s*\(\^[٠-٩0-9]{1,2}\))?',
    re.DOTALL | re.IGNORECASE,
)


def to_ascii(s: str) -> str:
    return s.translate(AR_DIGITS)


def norm(s: str) -> str:
    s = TASHKEEL_RE.sub("", s)
    return (
        s.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ٱ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
    )


TIRMIDHI_COMMENT_START_RE = re.compile(
    r"^(?:و\s*)?(?:"
    r"قال\s+ابو\s+عيسي|"
    r"هذا\s+(?:حديث|الحديث|اسناد|اصح|هو\s+اصح|اشبه|احسن|قول)|"
    r"حديث\s+(?:حسن|صحيح|غريب|ضعيف|منكر|ليس|لا\s+يصح|مضطرب|مرسل|موقوف|منقطع)|"
    r"حديث\s+[^\.\n]{2,45}?(?:حديث\s+|اصح\s+شيء|احسن\s+شيء|لا\s+يروي|لا\s+نعرفه|ليس\s+|رواه\s+|انما\s+)|"
    r"في\s+الباب\b|"
    r"العمل\s+علي\s+هذا|العمل\s+عليه|"
    r"قد\s+روي|روي\s+(?:عن|هذا|بعضهم|شعبه|سفيان|مالك|حماد|غير|من|ايضا|ابن|قتاده|الزهري|يحيي|اسماعيل|الثوري|الاوزاعي|الاعمش|عمرو|ابو|مسعر|هشيم|جابر|عبد)|"
    r"هكذا\s+روي|انما\s+روي|هكذا\s+قال|"
    r"معني\s+(?:هذا|قوله)|تفسير\s+(?:هذا|قوله)|فقه\s+هذا|"
    r"سالت\s+محمدا|سمعت\s+محمدا|سمعت\s+محمد\s+بن\s+اسماعيل|قال\s+محمد\s+بن\s+اسماعيل|قال\s+محمد\s*:|قال\s+البخاري|"
    r"سمعت\s+ابا\s+زرعه|قال\s+ابو\s+زرعه|سمعت\s+الجارود|سمعت\s+اسحاق|سمعت\s+عبد\s+الله\s+بن\s+عبد\s+الرحمن|"
    r"الصحيح\s+(?:عن|ان|هو|عند)|المعروف\s+(?:عن|عند|ان)|لا\s+نعرفه|ليس\s+اسناده|"
    r"بهذا\s+يقول|قال\s+(?:الشافعي|احمد|اسحاق|مالك|سفيان|بعض\s+اهل\s+العلم|اهل\s+العلم|اكثر\s+اهل\s+العلم|غير\s+واحد\s+من\s+اهل\s+العلم)|"
    r"هو\s+قول\s+|اختلف\s+اهل\s+العلم|رخص\s+(?:قوم|بعض)\s+من\s+اهل\s+العلم|كره\s+(?:قوم|بعض)\s+من\s+اهل\s+العلم|"
    r"قد\s+(?:رخص|كره|ذهب|اختلف|تكلم|ضعف|اسند|ارسله|تابعه|وهم|تفرد|اخطا)|"
    r"اسناده\s+(?:ليس|ضعيف|حسن|صحيح|مضطرب)|في\s+اسناده)"
)


def classify_tirmidhi_verdict_quick(comm_text: str) -> str:
    if not comm_text.strip():
        return "none"
    cleaned = re.sub(r"\(\^[٠-٩0-9]{1,2}\)", "", comm_text)
    verdict_lines = []
    for ln in cleaned.splitlines():
        ln_n = re.sub(r"\s+", " ", norm(ln)).strip()
        if re.match(
            r"^(?:و\s*)?(?:قال\s+ابو\s+عيسي\s*:\s*)?"
            r"(?:هذا\s+(?:حديث|الحديث|اسناد)|"
            r"حديث\s+(?:حسن|صحيح|غريب|ضعيف|منكر|ليس|لا\s+يصح)|"
            r"حديث\s+[^\.\n]{2,45}?(?:حديث\s+|اصح\s+شيء|احسن\s+شيء|لا\s+يروي|لا\s+نعرفه|ليس\s+)|"
            r"اسناده\s+|وليس\s+اسناده|ليس\s+اسناده)",
            ln_n,
        ):
            verdict_lines.append(ln_n)
    if not verdict_lines:
        return "comment_no_verdict"
    v0 = verdict_lines[0][:140]
    if re.search(
        r"(?:حسن\s+صحيح|صحيح\s+غريب|حديث\s+صحيح|اسناده\s+صحيح|هو\s+صحيح|"
        r"اصح\s+شيء\s+في\s+(?:هذا\s+)?الباب\s+واحسن|احسن\s+شيء\s+في\s+(?:هذا\s+)?الباب\s+واصح)",
        v0,
    ):
        return "sahih_or_hasan_sahih"
    if re.search(
        r"(?:حديث\s+حسن|حسن\s+غريب|غريب\s+حسن|حسن\s+صالح|اسناده\s+حسن|حديث\s+جيد|جيد\s+غريب|"
        r"ليس\s+باسناده\s+باس)",
        v0,
    ):
        return "hasan"
    if re.search(
        r"(?:ليس\s+بصحيح|لا\s+يصح|حديث\s+منكر|\bمنكر\b|موضوع|باطل|حديث\s+ضعيف|اسناده\s+ضعيف|"
        r"ليس\s+اسناده\s+ب(?:صحيح|القوي|ذاك|متصل|ذلك)|فيه\s+اضطراب|في\s+اسناده\s+اضطراب|"
        r"اضطرب|مضطرب|في\s+اسناده\s+مقال|مرسل\b|غير\s+محفوظ|ليس\s+بمحفوظ|ليس\s+بالقوي|"
        r"ليس\s+هو\s+بالقوي|اسناد\s+مجهول|يضعف\s+في\s+الحديث|ذاهب\s+الحديث)",
        v0,
    ):
        return "weak"
    if re.search(r"(?:غريب\b|لا\s+نعرفه\s+الا|لا\s+يروي\s+الا|تفرد\s+به)", v0):
        return "gharib_only"
    return "other"


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.perf_counter()
    data = json.loads(RAW_PATH.read_text(encoding="utf-8"))
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    pages = data["pages"]
    m_meta = meta["meta"]
    idx = meta["indexes"]
    aps = int(m_meta.get("author_page_start") or 1)
    non_auth = {int(x) for x in idx.get("non_author", [])}

    vol_info: dict[str, dict] = {}
    tags = Counter()
    span_levels = Counter()
    entities = Counter()
    ligs = Counter()
    sep_counts = Counter()
    dot_filler_pages: list[int] = []
    eq_start = 0
    eq_end = 0
    broken_neg = 0

    page_records: list[tuple[int, str, int | None, str]] = []
    fn_stream: list[tuple[int, str]] = []

    for i, p in enumerate(pages):
        idx1 = i + 1
        vol = str(p.get("vol") or "")
        pg = p.get("page")
        if vol not in vol_info:
            vol_info[vol] = {"count": 0, "first_idx": i, "last_idx": i, "first_pg": pg, "last_pg": pg}
        vol_info[vol]["count"] += 1
        vol_info[vol]["last_idx"] = i
        vol_info[vol]["last_pg"] = pg

        raw_t = str(p.get("text") or "")
        for tm in re.finditer(r"<([a-zA-Z0-9_-]+)(?:\s[^>]*)?>", raw_t):
            tags[tm.group(1)] += 1
        for sl in re.finditer(r'data-level="(\d+)"', raw_t):
            span_levels[sl.group(1)] += 1
        for em in re.finditer(r"&[a-zA-Z0-9#]+;", raw_t):
            entities[em.group(0)] += 1
        for ch in raw_t:
            o = ord(ch)
            if 0xFD3E <= o <= 0xFDFF or o in (0xFDF2, 0xFDFA, 0xFDFB, 0xFDFD, 0xFDFE):
                ligs[f"U+{o:04X}({ch})"] += 1
        broken_neg += raw_t.count("¬")

        if idx1 in non_auth:
            continue

        tu = html.unescape(raw_t)
        if UNDERSCORE_RE.search(tu):
            sep_counts["underscores"] += 1
            raw_b, raw_f = UNDERSCORE_RE.split(tu, maxsplit=1)
        else:
            sep_counts["none"] += 1
            raw_b, raw_f = tu, ""

        if DOT_FILLER_RE.search(raw_b):
            dot_filler_pages.append(idx1)
        if raw_f.strip().startswith("="):
            eq_start += 1
        if raw_f.strip().endswith("="):
            eq_end += 1

        body, fn_raw = split_risalah_page(raw_t)
        page_records.append((idx1, vol, pg, body))
        fn_stream.append((idx1, fn_raw))

    fn_map = stitch_risalah_footnotes(fn_stream, marker_style="caret")

    # Body caret match check
    caret_total = 0
    caret_matched = 0
    for idx1, _, _, body in page_records:
        for m in re.finditer(r"\(\^([٠-٩0-9]{1,2})\)", body):
            caret_total += 1
            if (idx1, int(to_ascii(m.group(1)))) in fn_map:
                caret_matched += 1

    # Segment blocks
    blocks: list[dict] = []
    cur: dict | None = None
    num_kind = Counter()
    for idx1, vol, pg, body in page_records:
        b = TITLE_SPAN_RE.sub("\n", body)
        for ln in b.splitlines():
            ls = ln.strip()
            if not ls:
                continue
            if ls in ("﷽", "عن رسول الله ﷺ", "عن رسول الله - ﷺ -") and cur is not None:
                continue
            m_sl = re.match(r"^([٠-٩0-9]{1,5})\s*/\s*([٠-٩0-9]{1,2})\s*[-–—]\s*(.*)$", ls)
            m_mm = re.match(r"^([٠-٩0-9]{1,5})\s*(?:م|\(م\))\s*[-–—]\s*(.*)$", ls)
            m_d = re.match(r"^([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$", ls)
            if m_sl:
                num_kind["slash"] += 1
                cur = {
                    "num": f"{to_ascii(m_sl.group(1))}/{to_ascii(m_sl.group(2))}",
                    "base": int(to_ascii(m_sl.group(1))),
                    "vol": vol,
                    "pg": pg,
                    "lines": [(idx1, m_sl.group(3).strip())],
                }
                blocks.append(cur)
            elif m_mm:
                num_kind["marginal_m"] += 1
                cur = {
                    "num": f"{to_ascii(m_mm.group(1))} (م)",
                    "base": int(to_ascii(m_mm.group(1))),
                    "vol": vol,
                    "pg": pg,
                    "lines": [(idx1, m_mm.group(2).strip())],
                }
                blocks.append(cur)
            elif m_d and not re.match(r"^(?:باب\b|ابواب\b|كتاب\b)", norm(m_d.group(2).strip())):
                num_kind["dash"] += 1
                cur = {
                    "num": to_ascii(m_d.group(1)),
                    "base": int(to_ascii(m_d.group(1))),
                    "vol": vol,
                    "pg": pg,
                    "lines": [(idx1, m_d.group(2).strip())],
                }
                blocks.append(cur)
            elif cur is not None:
                cur["lines"].append((idx1, ls))

    base_nums = {b["base"] for b in blocks}
    missing_in_range = sorted(set(range(1, max(base_nums) + 1)) - base_nums)

    # Structural & Dual-Verdict metrics
    newline_sahabi = 0
    tahwil_cnt = 0
    wafi_bab_cnt = 0
    wal_amal_cnt = 0
    qala_abu_isa_cnt = 0
    tirm_verdict_dist = Counter()
    arnaut_verdict_dist = Counter()
    dual_matrix = Counter()

    prev_v = None
    for b in blocks:
        lns = b["lines"]
        full_n = norm("\n".join(x[1] for x in lns))
        if re.search(
            r"(?:^|[\s،.:؛\-])(?:\(\s*ح\s*\)|ح)[\s،.:؛\-\n]+(?:و?(?:حدثن|اخبرن|انبان|قال\s+(?:و)?حدثن))",
            full_n,
        ):
            tahwil_cnt += 1
        if "ابو عيسي" in full_n or "ابا عيسي" in full_n:
            qala_abu_isa_cnt += 1
        if re.search(r"(?m)^(?:و)?في\s+الباب", full_n):
            wafi_bab_cnt += 1
        if re.search(r"(?m)^(?:و)?العمل\s+علي", full_n):
            wal_amal_cnt += 1
        if len(lns) >= 2 and re.match(
            r"^(?:عن|ان|سمعت|حدثن|اخبرن|قال|قالت|شهدت|رايت|اتيت)\s+", norm(lns[1][1])
        ):
            newline_sahabi += 1

        split_idx = len(lns)
        for li in range(1, len(lns)):
            if TIRMIDHI_COMMENT_START_RE.match(norm(lns[li][1]).strip()):
                split_idx = li
                break
        body_lns = lns[:split_idx]
        comm_lns = lns[split_idx:]
        comm_text = "\n".join(x[1] for x in comm_lns)

        body_fns = [
            fn_map[(p_idx, int(to_ascii(m.group(1))))]
            for p_idx, ln in body_lns
            for m in re.finditer(r"\(\^([٠-٩0-9]{1,2})\)", ln)
            if (p_idx, int(to_ascii(m.group(1)))) in fn_map
        ]
        v = classify_arnaut_verdict(body_fns, compiler_name="الترمذي", prev_verdict=prev_v)
        if v.grade_tier != "unknown":
            prev_v = v
        tv = classify_tirmidhi_verdict_quick(comm_text)
        arnaut_verdict_dist[v.grade_tier] += 1
        tirm_verdict_dist[tv] += 1
        dual_matrix[(v.grade_tier, tv)] += 1

    elapsed = time.perf_counter() - t0
    print(f"=== JAMI AL-TIRMIDHI 1363 DIAGNOSTIC SUMMARY ({elapsed:.2f}s) ===")
    print(
        f"Total pages={len(pages)} | Intro(non_author)={len(non_auth)} | "
        f"Author pages={len(page_records)} | Dot-filler={len(dot_filler_pages)} | "
        f"author_page_start={aps}"
    )
    print("Volumes:")
    for v, st in vol_info.items():
        print(
            f"  vol={v}: count={st['count']}, idx={st['first_idx']}..{st['last_idx']}, "
            f"pg={st['first_pg']}..{st['last_pg']}"
        )
    print(f"Tags: {tags.most_common()} | Span levels: {span_levels.most_common()} | Entities: {entities.most_common()}")
    print(f"Broken '¬': {broken_neg} | Top ligatures: {ligs.most_common(12)}")
    print(f"Headings (meta): {len(idx.get('headings', []))} | meta has 'numbers': {'numbers' in idx}")
    print(
        f"Separators: {dict(sep_counts)} | Footnotes stitched={len(fn_map)} | "
        f"eq_start={eq_start} | eq_end={eq_end} | Body (^N) match={caret_matched}/{caret_total} "
        f"({100.0 * caret_matched / max(1, caret_total):.2f}%)"
    )
    print(
        f"Hadith blocks={len(blocks)} ({dict(num_kind)}) | Unique base=1..{max(base_nums)} "
        f"({len(base_nums)}/{max(base_nums)}, missing={len(missing_in_range)})"
    )
    print(
        f"Newline-Before-Sahabi={newline_sahabi}/{len(blocks)} ({100.0 * newline_sahabi / len(blocks):.1f}%) | "
        f"Tahwil(ح)={tahwil_cnt} | 'قال أبو عيسى'={qala_abu_isa_cnt} | "
        f"'وفي الباب'={wafi_bab_cnt} | 'والعمل على هذا'={wal_amal_cnt}"
    )
    print(f"Preliminary Arna'ut grades: {dict(arnaut_verdict_dist)}")
    print(f"Imam al-Tirmidhi inline grades: {dict(tirm_verdict_dist)}")
    tirm_rescue = (
        dual_matrix[("daif_consensus", "sahih_or_hasan_sahih")]
        + dual_matrix[("daif_consensus", "hasan")]
    )
    tirm_weak_arn_auth = (
        dual_matrix[("sahih", "weak")] + dual_matrix[("hasan", "weak")]
    )
    print(
        f"Dual-Grading Conflicts: Arna'ut-weak + Tirmidhi-sahih/hasan (mukhtalaf rescues) = {tirm_rescue} | "
        f"Arna'ut-auth + Tirmidhi-weak = {tirm_weak_arn_auth}"
    )


if __name__ == "__main__":
    main()
