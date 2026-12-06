"""Comprehensive in-RAM structural diagnostic for Musnad Ahmad (turath_id=25794).

Runs completely locally in RAM without printing raw book dumps to stdout.
Produces exact verified metrics for the A2 Structure Report:
  docs/reports/structure/08_25794_ahmad_structure_report.md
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
    _score_verdict_candidate,
    classify_arnaut_verdict,
    extract_cross_ref_hadith_num,
    split_risalah_page,
    stitch_risalah_footnotes,
)

RAW_PATH = ROOT / "data" / "raw" / "25794.json"
META_PATH = ROOT / "data" / "raw" / "25794.meta.json"

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
TASHKEEL_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
DOT_FILLER_RE = re.compile(r"(?m)^\s*(?:[\.…]\s*){4,}\s*$")
QURAN_BLOCK_RE = re.compile(r"﴿[^﴾]*﴾")

# Inline hadith split: supports 1-2 symbols (•, °, *, (•), "), slash digits/letters, and ':' / ']' before numbers
INLINE_HADITH_SPLIT_RE = re.compile(
    r"([\.\)\"»؟!\]\:])\s+"
    r"((?:(?:\(•\)|[•°\*\"])\s*){0,2}[٠-٩0-9]{1,5}"
    r"(?:\s*(?:/\s*[٠-٩0-9أبج]|[\(\s]*م[\)\s]*|\(\s*[٠-٩0-9]{1,2}\s*\)|،\s*[٠-٩0-9]{1,5}))?\s*[-–—]\s*"
    r"(?:\(\s*م\s*\)\s*)?"
    r"(?:\[?\s*ق[\u064B-\u065F]*ال|ح[\u064B-\u065F]*د[\u064B-\u065F]*ث|"
    r"أ[\u064B-\u065F]*خ[\u064B-\u065F]*ب|أ[\u064B-\u065F]*ن[\u064B-\u065F]*ب|"
    r"ع[\u064B-\u065F]*ن\s|س[\u064B-\u065F]*م[\u064B-\u065F]*ع[\u064B-\u065F]*ت\s|"
    r"و[\u064B-\u065F]*ج[\u064B-\u065F]*د[\u064B-\u065F]*ت|ق[\u064B-\u065F]*ر[\u064B-\u065F]*أ[\u064B-\u065F]*ت|"
    r"و[\u064B-\u065F]*ح[\u064B-\u065F]*د[\u064B-\u065F]*ث|و[\u064B-\u065F]*ق[\u064B-\u065F]*ال|"
    r"و[\u064B-\u065F]*س[\u064B-\u065F]*م[\u064B-\u065F]*ع[\u064B-\u065F]*ت|و[\u064B-\u065F]*ذ[\u064B-\u065F]*ك[\u064B-\u065F]*ر|"
    r"\"|\(\s*[٠-٩0-9]{1,2}\s*\)))"
)


def to_ascii(s: str) -> str:
    return s.translate(AR_DIGITS)


def norm(s: str) -> str:
    return (
        TASHKEEL_RE.sub("", s)
        .replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ٱ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
    )


def is_ahmad_non_content_page(idx1: int, vol: str, page_num: int | None, body: str) -> str | None:
    """Return skip reason if this page is Vol-1 intro, per-volume cover/manuscript/bio intro, or errata."""
    if idx1 < 153:
        return "vol1_intro"
    b_nospan = re.sub(r"<span\b[^>]*>.*?</span>", "", body, flags=re.S | re.I)
    bn = norm(b_nospan).strip()
    if "استدراكان في ج" in bn and len(bn) < 120:
        return "vol39_estidrak_notice"
    # Never skip pages that contain actual <span> headings unless they are purely bio/intro pages
    has_span = "<span" in body.lower()
    if vol != "1" and (page_num is None or page_num <= 11):
        if any(
            k in bn
            for k in (
                "حقوق الطبع",
                "جميع الحقوق",
                "موسسه الرساله",
                "الموسوعه الحديثيه",
                "اشرف علي تحقيقه",
                "حقق هذا الجزء",
                "يمنع طبع",
                "الطبعه الاولي",
                "النسخ الخطيه المعتمده",
                "النسخ المعتمده في تحقيق",
                "اعتمد في تحقيق هذا",
                "اعتمدنا في تحقيق",
                "الرموز المستعمله في زيادات",
                "بقلم السندي",
                "بقلم: السندي",
                "ترجمه انس بن مالك",
                "مقدمه التحقيق",
                "وهذه القطعه لم يذكر تاريخ نسخها",
            )
        ):
            return "vol_front_matter"
        if not has_span and bn in ("", "بسم الله الرحمن الرحيم"):
            return "vol_blank_or_bismillah"
        if not has_span and re.match(r"^مسند\s+الامام\s+احمد", bn):
            return "vol_cover_title"
    return None


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.perf_counter()
    data = json.loads(RAW_PATH.read_text(encoding="utf-8"))
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    pages = data["pages"]
    idx = meta["indexes"]
    headings = idx["headings"]

    # Check p7252 specifically to confirm #9126
    b7252, _ = split_risalah_page(pages[7251]["text"])
    print("CHECK p7252 (#9126):", b7252[:260].replace("\n", " \\n "))

    vol_info: dict[str, dict[str, int | None]] = {}
    tag_counts: Counter[str] = Counter()
    entity_counts: Counter[str] = Counter()
    lig_counts: Counter[str] = Counter()
    span_levels: Counter[str] = Counter()
    span_no_level = 0

    for i, p in enumerate(pages):
        v = str(p["vol"])
        pg = p["page"]
        if v not in vol_info:
            vol_info[v] = {"count": 0, "first_idx": i + 1, "last_idx": i + 1, "first_pg": pg, "last_pg": pg}
        vol_info[v]["count"] = int(vol_info[v]["count"] or 0) + 1
        vol_info[v]["last_idx"] = i + 1
        vol_info[v]["last_pg"] = pg

        if i + 1 < 153:
            continue
        raw = p["text"]
        for mt in re.finditer(r"<([a-zA-Z0-9_-]+)(?:\s[^>]*)?>", raw):
            tag_counts[mt.group(1)] += 1
        for me in re.finditer(r"&[a-zA-Z0-9#]+;", raw):
            entity_counts[me.group(0)] += 1
        for ms in re.finditer(r"<span\b([^>]*)>", raw, re.I):
            ml = re.search(r'data-level="([^"]+)"', ms.group(1))
            if ml:
                span_levels[ml.group(1)] += 1
            else:
                span_no_level += 1
        for ch in raw:
            o = ord(ch)
            if 0xFD3E <= o <= 0xFDFF:
                lig_counts[f"U+{o:04X}({ch})"] += 1

    # Pass 1: Filter non-content pages & collect footnote stream
    skip_reasons: Counter[str] = Counter()
    sep_counts: Counter[str] = Counter()
    dot_filler_pages = 0
    fn_stream: list[tuple[int, str]] = []
    content_pages: list[tuple[int, str, int | None, str]] = []

    for i, p in enumerate(pages):
        idx1 = i + 1
        v = str(p["vol"])
        pg = p["page"]
        raw_unesc = html.unescape(p["text"])
        has_under = bool(re.search(r"\n\s*_{5,}\s*(?:\n|$)", raw_unesc))
        has_hr = "<hr" in raw_unesc.lower()
        body, fn_raw = split_risalah_page(p["text"])

        reason = is_ahmad_non_content_page(idx1, v, pg, body)
        if reason is not None:
            skip_reasons[reason] += 1
            continue

        if has_under:
            sep_counts["underscores"] += 1
        elif has_hr and fn_raw:
            sep_counts["hr"] += 1
        else:
            sep_counts["none"] += 1

        if DOT_FILLER_RE.search(re.split(r"\n\s*_{5,}\s*(?:\n|$)", raw_unesc, maxsplit=1)[0]):
            dot_filler_pages += 1

        fn_stream.append((idx1, fn_raw))
        content_pages.append((idx1, v, pg, body))

    fn_map = stitch_risalah_footnotes(fn_stream, marker_style="paren")
    eq_start = sum(1 for _, f in fn_stream if f.strip().lstrip("\u064B-\u065F").startswith("="))
    eq_end = sum(1 for _, f in fn_stream if f.strip().endswith("="))
    no_marker_cont = sum(
        1 for _, f in fn_stream if f.strip() and not re.match(r"^\s*\([٠-٩0-9]{1,2}\)", f.strip())
    )

    # Pass 2: Marker matching + Numbering events
    body_paren_total = 0
    body_paren_matched = 0
    referenced_fn_keys: set[tuple[int, int]] = set()
    quran_paren_blocks = 0

    num_events: list[tuple[int, str, int | None, int, str | None, str, str]] = []
    inline_splits = 0
    compound_splits = 0
    end_of_musnad_count = 0
    tahwil_count = 0
    qudsi_pages = 0

    for pidx, v, pg, body in content_pages:
        for qm in QURAN_BLOCK_RE.finditer(body):
            if re.search(r"\([٠-٩0-9]{1,3}\)", qm.group(0)):
                quran_paren_blocks += 1
        body_no_q = QURAN_BLOCK_RE.sub(" ", body)
        for bm in re.finditer(r"\(([٠-٩0-9]{1,2})\)", body_no_q):
            n = int(to_ascii(bm.group(1)))
            body_paren_total += 1
            if (pidx, n) in fn_map:
                body_paren_matched += 1
                referenced_fn_keys.add((pidx, n))

        b = re.sub(r"<span\b[^>]*>.*?</span>", "\n", body, flags=re.S | re.I)
        n_inl = len(INLINE_HADITH_SPLIT_RE.findall(b))
        inline_splits += n_inl
        b = INLINE_HADITH_SPLIT_RE.sub(r"\1\n\2", b)

        bn = norm(b)
        tahwil_count += len(re.findall(r"(?:^|[\s،\.\(\-\[])ح(?:$|[\s،\.\)\-\]])", bn))
        if re.search(r"(?:قال الله تعالي|قال الله عز وجل|يقول الله|عن ربه|يرويه عن ربه)", bn):
            qudsi_pages += 1
        if re.search(r"(?:هذا\s+)?اخر\s+(?:مسند|احاديث)\s+", bn):
            end_of_musnad_count += 1

        lines = [ln.strip() for ln in b.splitlines() if ln.strip()]
        for li, raw_ls in enumerate(lines):
            ls = re.sub(r"^[\u064B-\u065F\u0670]+([٠-٩0-9])", r"\1", raw_ls)
            # Strip optional leading stray quote or footnote marker before a 4-5 digit hadith number (e.g. '"١٦١٥٢-', '(١) ١٧٤٦١ -')
            ls_clean = re.sub(r'^(?:"|\([٠-٩0-9]{1,2}\)\s*)(?=[٠-٩0-9]{4,5}\s*[-–—])', "", ls)
            # Compound header: '٩٩٣٦، ٩٩٣٧ - ...'
            m_comp = re.match(r"^([٠-٩0-9]{1,5})\s*[،,]\s*([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$", ls_clean)
            if m_comp:
                n1, n2 = int(to_ascii(m_comp.group(1))), int(to_ascii(m_comp.group(2)))
                num_events.append((pidx, v, pg, n1, None, "compound", m_comp.group(3)[:45]))
                num_events.append((pidx, v, pg, n2, None, "compound_second", m_comp.group(3)[:45]))
                compound_splits += 1
                continue
            # Symbol-prefixed Zawa'id / Wijadah / Star: 1-2 symbols (•, (•), °, *, °•, °*)
            m_sym = re.match(
                r"^((?:(?:\(•\)|[•°\*])\s*){1,2})([٠-٩0-9]{1,5})(?:\s*/\s*([٠-٩0-9أبج]{1,2})|\s*(م)|\s*\([٠-٩0-9]{1,2}\))?\s*[-–—]\s*(.*)$",
                ls_clean,
            )
            if m_sym:
                sym = re.sub(r"\s+", "", m_sym.group(1))
                n_val = int(to_ascii(m_sym.group(2)))
                sub = f"/{to_ascii(m_sym.group(3))}" if m_sym.group(3) else (" (م)" if m_sym.group(4) else None)
                if "•" in sym and "°" in sym:
                    kind = "double_wijadah_abdullah"
                elif "*" in sym and "°" in sym:
                    kind = "double_wijadah_star"
                elif "•" in sym:
                    kind = "bullet_abdullah"
                elif "°" in sym:
                    kind = "circle_wijadah"
                else:
                    kind = "star_abihi_and_other"
                num_events.append((pidx, v, pg, n_val, sub, kind, m_sym.group(5)[:45]))
                continue
            m_sl = re.match(r"^([٠-٩0-9]{1,5})\s*/\s*([٠-٩0-9أبج]{1,2})\s*[-–—]\s*(.*)$", ls_clean)
            if m_sl:
                num_events.append(
                    (pidx, v, pg, int(to_ascii(m_sl.group(1))), f"/{to_ascii(m_sl.group(2))}", "slash", m_sl.group(3)[:45])
                )
                continue
            m_mg = re.match(r"^([٠-٩0-9]{1,5})\s*[\(\s]*(م)[\)\s]*[-–—]\s*(.*)$", ls_clean)
            if m_mg:
                num_events.append((pidx, v, pg, int(to_ascii(m_mg.group(1))), " (م)", "marginal", m_mg.group(3)[:45]))
                continue
            m_da = re.match(r"^([٠-٩0-9]{1,5})\s*[-–—]\s*(.*)$", ls_clean)
            if m_da:
                rest = m_da.group(2).strip()
                if re.match(r"^(?:باب\b|كتاب\b|مسند\b)", norm(rest)):
                    continue
                num_events.append((pidx, v, pg, int(to_ascii(m_da.group(1))), None, "dash", rest[:45]))
                continue
            m_nd = re.match(r"^([٠-٩0-9]{1,5})\s+(.*)$", ls_clean)
            if m_nd and re.match(r"^(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا|وحدثنا|سمعت|عن |قال عبد الله)", norm(m_nd.group(2))):
                num_events.append((pidx, v, pg, int(to_ascii(m_nd.group(1))), None, "nodash", m_nd.group(2)[:45]))
                continue

    # Monotonic typo repair (including adjacent duplicate like 16663, 16663 -> 16662, 16663!)
    repaired_nums = [ev[3] for ev in num_events]
    repaired_typos = []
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

    cov_raw = {ev[3] for ev in num_events if 1 <= ev[3] <= 27647}
    cov_rep = {n for n in repaired_nums if 1 <= n <= 27647}
    missing = [n for n in range(1, 27648) if n not in cov_rep]

    # Fast verdict classification preview across fn_map (zero slow double-passes)
    fn_tier_counts = Counter()
    mukarrar_refs = 0
    cross_refs = 0
    for ftxt in fn_map.values():
        head = _norm_ar_fast(ftxt[:220])
        fs = re.split(r"(?:(?<!\.)\.(?!\.)|\n)", head)[0].strip()
        if re.search(r"مكرر\s*\(?[٠-٩0-9]+", head):
            mukarrar_refs += 1
        if extract_cross_ref_hadith_num(ftxt) is not None:
            cross_refs += 1
        if _score_verdict_candidate(ftxt) < 0:
            fn_tier_counts["editorial"] += 1
        elif re.match(r"^(?:اسناده صحيح|اسناد صحيح|حديث صحيح|صحيح|اسانيده صحيحه|اسناده قوي|اسناده جيد|الاسناد الاول صحيح|اسناد احمد صحيح|بعضه صحيح|حديث جيد|اثر صحيح|اثر اسناده صحيح)", fs):
            fn_tier_counts["sahih_family"] += 1
        elif re.match(r"^(?:اسناده حسن|اسناد حسن|حديث حسن|حسن|اثر حسن|محتمل للتحسين|قابل للتحسين)", fs):
            fn_tier_counts["hasan_family"] += 1
        elif re.match(r"^(?:رجاله ثقات|رجال اسناده ثقات|رجاله رجال)", fs):
            fn_tier_counts["rijal_thiqat"] += 1
        elif re.match(r"^(?:اسناده ضعيف|اسناد ضعيف|اسناده\.|اسناد\.|اسناده فيه ضعف|حديث ضعيف|ضعيف|منكر|موضوع|شاذ|باطل|مرسل|منقطع|معضل|مضطرب|معل|تالف|واه|لا يصح|في اسناده|في سنده)", fs):
            fn_tier_counts["weak_family"] += 1
        elif re.match(r"^(?:هو مكرر|وهو مكرر|مكرر|اسناده كسابقه|اسناده هو اسناد سابقه|اسناده اسناد سابقه|تقدم|سلف|انظر)", fs):
            fn_tier_counts["cross_ref_only"] += 1
        else:
            fn_tier_counts["other_editorial_or_bio"] += 1

    elapsed = time.perf_counter() - t0
    print(f"\n=== MUSNAD AHMAD 25794 DIAGNOSTIC SUMMARY ({elapsed:.2f}s) ===")
    print(f"Total pages={len(pages):,} | Volumes={len(vol_info)} | Skipped non-content={sum(skip_reasons.values())} ({dict(skip_reasons)}) | Author content pages={len(content_pages):,}")
    print(f"Dot-filler pages={dot_filler_pages:,} | End-of-musnad colophon pages={end_of_musnad_count}")
    print(f"Tags={tag_counts.most_common(10)} | Entities={entity_counts.most_common(10)}")
    print(f"Span levels={dict(span_levels)} | spans missing data-level={span_no_level}")
    print(f"Top ligatures={lig_counts.most_common(15)}")
    print(f"Headings (meta): total={len(headings)}, intro(<p153)={sum(1 for h in headings if h['page']<153)}, content(>=p153)={sum(1 for h in headings if h['page']>=153)}, levels={dict(Counter(h['level'] for h in headings))}")
    print(f"Separators on content pages={dict(sep_counts)}")
    print(f"Footnote stitching: total_blocks={len(fn_map):,}, eq_start={eq_start:,}, eq_end={eq_end:,}, no_marker_cont={no_marker_cont:,}")
    print(f"Body (N) outside Quran ﴿...﴾: matched={body_paren_matched:,}/{body_paren_total:,} ({body_paren_matched/max(1,body_paren_total)*100:.2f}%) | referenced_fn={len(referenced_fn_keys):,}/{len(fn_map):,} | quran_paren_blocks={quran_paren_blocks}")
    print(f"Numbering events: total={len(num_events):,} | kinds={dict(Counter(e[5] for e in num_events))} | inline_splits={inline_splits:,} | compound={compound_splits}")
    print(f"Monotonic typo repairs ({len(repaired_typos)}):")
    for rt in repaired_typos:
        print(" ", rt)
    print(f"Coverage 1..27647: raw={len(cov_raw):,}/27,647 ({len(cov_raw)/27647*100:.3f}%) | after_repair={len(cov_rep):,}/27,647 ({len(cov_rep)/27647*100:.3f}%) | missing={missing}")
    print(f"Footnote preview (before Ahmad upgrades): {dict(fn_tier_counts)} | cross_refs={cross_refs:,} | mukarrar_refs={mukarrar_refs:,}")
    print(f"Tahwil(ح)={tahwil_count:,} | Qudsi_pages={qudsi_pages:,}")


if __name__ == "__main__":
    main()
