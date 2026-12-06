"""Comprehensive in-RAM structural diagnostic for Muwatta Malik (turath_id=1699).

Runs completely locally in RAM without printing raw book dumps to stdout.
Produces exact verified metrics for the A2 Structure Report:
  docs/reports/structure/07_1699_malik_structure_report.md
"""
from __future__ import annotations

from collections import Counter, defaultdict
import html
import json
from pathlib import Path
import re
import time

from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    normalize_ar,
    strip_diacritics,
)

ROOT = Path(__file__).resolve().parents[3]
RAW_PATH = ROOT / "data" / "raw" / "1699.json"
META_PATH = ROOT / "data" / "raw" / "1699.meta.json"

TITLE_SPAN_RE = re.compile(r'<span\s+data-type="title"([^>]*)>(.*?)</span>', re.DOTALL)
NUM_SPLIT_RE = re.compile(r"(?m)(?=^\s*[٠-٩0-9]{1,4}\s*[-–—]\s*)")
NUM_HEAD_RE = re.compile(r"^\s*([٠-٩0-9]{1,4})\s*[-–—]\s*(.*)$", re.DOTALL)

# 'قال مالك' / 'قال يحيى: قال مالك' followed immediately by an isnad opener is a NARRATION, NOT Malik's own opinion!
MALIK_ISNAD_OPENER_RE = re.compile(
    r"^(?:و\s*)?(?:قال\s+يحيي\s*[:,،]?\s*)?قال\s+مالك\s*[:,،]?\s*"
    r"(?:(?:و\s*)?(?:حدثن[اي]|اخبرن[اي]|بلغني|انه\s+بلغه|ان\s+)|عن\s+)"
)
PURE_MALIK_FIQH_RE = re.compile(
    r"^(?:و\s*)?(?:"
    r"قال\s+يحيي\s*[:,،]?\s*(?:قال\s+مالك|سمعت\s+مالكا|وسمعت\s+مالكا|سيل\s+مالك|وسيل\s+مالك)|"
    r"حدثني\s+يحيي\s*[،,]?\s*(?:وسمعت|سمعت)\s+مالكا|"
    r"(?:قال|سيل|وسيل)\s+مالك\b|"
    r"(?:«\s*)?(?:و?حدثني\s+(?:يحيي\s*[،,]?\s*)?(?:عن\s+)?)?مالك\s*(?:»)?\s*[،,]?\s*(?:قال\s*:\s*)?(?:«|\"|\s)*"
    r"(?:الامر|السنه|احسن\s+ما\s+سمعت|ان\s+احسن\s+ما\s+سمعت|انه\s+(?:ادرك|سمع\s+(?:بعض\s+)?اهل\s+العلم)|ليس\s+علي\s+الرجل)"
    r")"
)
TRAILING_MALIK_RE = re.compile(
    r"(?:قال\s+يحيي\s*[:,،]?\s*(?:و\s*)?(?:قال\s+مالك|سمعت\s+مالكا|سيل\s+مالك)|"
    r"(?:و\s*)?(?:قال|سيل)\s+مالك\b|"
    r"(?:و\s*)?سمعت\s+مالكا\s+يقول)"
)
MUH_PROPHET_RE = re.compile(r"(?:رسول\s+الله|النبي|نبي\s+الله\s*ﷺ)")
BALAGH_RE = re.compile(r"(?:انه\s+بلغه|بلغني|انه\s+بلغها)")
STUB_END_RE = re.compile(
    r"(?:مثل\s+ذلك|بمثل\s+ذلك|بمثله|مثله|نحوه|نحو\s+ذلك|مثل\s+قول\s+\S+(?:\s+\S+){0,3})\s*[\.\"\'»]*$"
)


def unwrap_page(raw_text: str) -> list[tuple[str, str]]:
    """Extract ordered ('title1'|'title2'|'text', content) events, rescuing swallowed spans."""
    text = html.unescape(raw_text)
    events: list[tuple[str, str]] = []
    pos = 0
    for m in TITLE_SPAN_RE.finditer(text):
        before = text[pos : m.start()].strip()
        if before:
            events.append(("text", before))
        attrs = m.group(1)
        inner = m.group(2)
        m_lvl = re.search(r'data-level="(\d+)"', attrs)
        lvl = int(m_lvl.group(1)) if m_lvl else 2
        if "\n\n" in inner:
            head, swallowed = inner.split("\n\n", 1)
            events.append((f"title{lvl}", re.sub(r"\s+", " ", head).strip()))
            if swallowed.strip():
                events.append(("swallowed_text", swallowed.strip()))
        else:
            events.append((f"title{lvl}", re.sub(r"\s+", " ", inner).strip()))
        pos = m.end()
    after = text[pos:].strip()
    if after:
        events.append(("text", after))

    merged: list[tuple[str, str]] = []
    for kind, val in events:
        if kind == "text" and merged and merged[-1][0] == "swallowed_text":
            merged[-1] = ("text", merged[-1][1] + " " + val)
        else:
            merged.append((kind, val))
    return [("text" if k == "swallowed_text" else k, v) for k, v in merged]


def run() -> None:
    t0 = time.perf_counter()
    raw = json.loads(RAW_PATH.read_text(encoding="utf-8"))
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    pages = raw["pages"]
    m_meta = meta.get("meta", {})
    indexes = meta.get("indexes", {})

    # 1. Volume geometry
    vol_stats: dict[str, dict[str, int]] = {}
    for idx0, pg in enumerate(pages):
        v = str(pg.get("vol"))
        pnum = int(str(pg.get("page")).translate(ARABIC_CHAR_MAP))
        if v not in vol_stats:
            vol_stats[v] = {"count": 0, "idx_first": idx0 + 1, "idx_last": idx0 + 1, "pg_min": pnum, "pg_max": pnum}
        st = vol_stats[v]
        st["count"] += 1
        st["idx_last"] = idx0 + 1
        st["pg_min"] = min(st["pg_min"], pnum)
        st["pg_max"] = max(st["pg_max"], pnum)

    # 2. Markup, entities, ligatures, weird chars
    all_raw = "\n".join(p.get("text", "") for p in pages)
    tags = Counter(re.findall(r"<([a-zA-Z0-9_-]+)(?:\s|>|/)", all_raw))
    entities = Counter(re.findall(r"&[a-zA-Z0-9#]+;", all_raw))
    ligs = Counter(re.findall(r"[\uFD3E-\uFDFF]", all_raw))
    page_markers = len(re.findall(r"⦗[^⦘]*⦘", all_raw))
    bracket_nums = len(re.findall(r"\[[٠-٩0-9]{1,4}\]", all_raw))
    fn_seps = len(re.findall(r"(?m)^\s*_{5,}\s*$", all_raw))
    hr_tags = tags.get("hr", 0)
    hash_at_pages = [
        (i + 1, re.findall(r".{0,25}[#@].{0,25}", html.unescape(p["text"])))
        for i, p in enumerate(pages)
        if "#" in p["text"] or "@" in p["text"]
    ]
    rep_quote_pages = [i + 1 for i, p in enumerate(pages) if '""' in html.unescape(p["text"])]

    # 3. Span & page taxonomy
    title_only_pages = 0
    span_with_extra = 0
    multi_span_pages = 0
    no_level_spans = 0
    swallowed_spans: list[tuple[int, str]] = []
    for idx0, pg in enumerate(pages):
        p1 = idx0 + 1
        t = html.unescape(pg["text"]).strip()
        spans = list(TITLE_SPAN_RE.finditer(t))
        if len(spans) > 1:
            multi_span_pages += 1
        for sp in spans:
            if "data-level=" not in sp.group(1):
                no_level_spans += 1
            if "\n\n" in sp.group(2):
                swallowed_spans.append((p1, sp.group(2).split("\n\n", 1)[0].strip()))
        if spans:
            rem = TITLE_SPAN_RE.sub("", t).strip()
            if not rem:
                title_only_pages += 1
            else:
                span_with_extra += 1

    # 4. Walk all pages, extract numbered/unnumbered items, check 61 Kutub completeness & commentaries
    cur_kitab_num = 0
    kitab_order: list[tuple[int, str]] = []
    kitab_nums: dict[int, list[tuple[int, int]]] = defaultdict(list)
    bare_headings: list[tuple[int, str]] = []
    multi_num_pages = 0

    malik_isnad_openers = 0
    pure_malik_num = 0
    pure_malik_unnum = 0
    unnum_isnad = 0
    unnum_other_continuations = 0
    unnum_other_standalone = 0
    trail_malik_total = 0
    trail_malik_in_proph = 0
    trail_malik_ge30 = 0
    proph_total = 0
    balagh_proph = 0
    balagh_nonproph = 0
    ref_stubs_count = 0

    for idx0, pg in enumerate(pages):
        p1 = idx0 + 1
        evs = unwrap_page(pg["text"])
        page_num_starts = 0
        for kind, val in evs:
            if kind == "title1":
                m_kn = re.match(r"^\s*([٠-٩0-9]+)\s*[-–—]", val)
                cur_kitab_num = int(m_kn.group(1).translate(ARABIC_CHAR_MAP)) if m_kn else cur_kitab_num + 1
                kitab_order.append((cur_kitab_num, val))
            elif kind == "title2":
                continue
            else:
                # Ignore stray quote artifacts like '"' or '""""""' or single spilled word 'وَحَدَّثَنِي'
                stripped_q = val.strip(' "\'«»')
                if not stripped_q or stripped_q == "وَحَدَّثَنِي":
                    continue
                chunks = [c.strip() for c in NUM_SPLIT_RE.split(val) if c.strip()]
                for ch in chunks:
                    m_nh = NUM_HEAD_RE.match(ch)
                    if m_nh:
                        page_num_starts += 1
                        num = int(m_nh.group(1).translate(ARABIC_CHAR_MAP))
                        kitab_nums[cur_kitab_num].append((p1, num))
                        body = m_nh.group(2).strip()
                    else:
                        body = ch
                        nb0 = normalize_ar(body)
                        if re.match(r"^(?:باب|كتاب)\b", nb0) and "\n" not in body and len(body) < 160:
                            bare_headings.append((p1, body))
                            continue

                    unv = strip_diacritics(body).translate(ARABIC_CHAR_MAP)
                    is_malik_isnad = bool(MALIK_ISNAD_OPENER_RE.match(unv))
                    if is_malik_isnad:
                        malik_isnad_openers += 1
                    is_pure_malik = (not is_malik_isnad) and bool(PURE_MALIK_FIQH_RE.match(unv))
                    if is_pure_malik:
                        if m_nh:
                            pure_malik_num += 1
                        else:
                            pure_malik_unnum += 1
                        continue

                    if not m_nh:
                        if re.match(r"^(?:«\s*)?(?:و\s*)?(?:حدثن[اي]|اخبرن[اي]|عن\s+مالك|قال\s+مالك)", unv):
                            unnum_isnad += 1
                        elif re.match(r"^(?:قال\s+(?:ابو\s+عبيد|القاسم|ابن\s+شهاب)|وقد\s+(?:امر|قال)|وانه\s+بلغني|باب\s+)", unv):
                            unnum_other_standalone += 1
                        else:
                            unnum_other_continuations += 1
                            continue

                    # Trailing Malik commentary check (excluding 'بن مالك' and 'قال مالك: وحدثني/وبلغني/عن')
                    trail_pos = None
                    for mm in TRAILING_MALIK_RE.finditer(unv):
                        if mm.start() <= 12:
                            continue
                        pre = unv[max(0, mm.start() - 10) : mm.start()]
                        if "بن " in pre[-6:] or "ابن " in pre[-7:]:
                            continue
                        if MALIK_ISNAD_OPENER_RE.match(unv[mm.start() :]):
                            continue
                        trail_pos = mm.start()
                        break

                    core = unv[:trail_pos] if trail_pos is not None else unv
                    if trail_pos is not None:
                        trail_malik_total += 1
                        tail_words = len(unv[trail_pos:].split())
                        if tail_words >= 30:
                            trail_malik_ge30 += 1
                        if MUH_PROPHET_RE.search(core):
                            trail_malik_in_proph += 1

                    is_proph = bool(MUH_PROPHET_RE.search(core))
                    if is_proph:
                        proph_total += 1
                    if BALAGH_RE.search(core[:160]):
                        if is_proph:
                            balagh_proph += 1
                        else:
                            balagh_nonproph += 1
                    if STUB_END_RE.search(core) and len(core.split()) <= 35:
                        ref_stubs_count += 1

        if page_num_starts > 1:
            multi_num_pages += 1

    sum_max = 0
    total_numbered = 0
    total_missing = 0
    total_dups = 0
    dup_details = []
    for kn, _ in kitab_order:
        ns = [n for _, n in kitab_nums[kn]]
        mx = max(ns) if ns else 0
        sum_max += mx
        total_numbered += len(ns)
        c = Counter(ns)
        dups = {k: v for k, v in c.items() if v > 1}
        miss = [x for x in range(1, mx + 1) if x not in c]
        total_missing += len(miss)
        total_dups += sum(v - 1 for v in dups.values())
        if dups:
            dup_details.append((kn, dups))

    elapsed = time.perf_counter() - t0
    print(f"=== MUWATTA MALIK 1699 DIAGNOSTIC SUMMARY ({elapsed:.2f}s) ===")
    print(f"Pages={len(pages)} | non_author={len(indexes.get('non_author', []))} | author_page_start={m_meta.get('author_page_start')}")
    print(f"meta.indexes: headings={len(indexes.get('headings', []))}, number_max={indexes.get('number_max')} (PER-KITAB MAX TRAP!)")
    for v, st in vol_stats.items():
        print(f"  vol={v}: turath_pages={st['count']}, idx={st['idx_first']}..{st['idx_last']}, print_pg={st['pg_min']}..{st['pg_max']}")
    print(f"Tags={tags.most_common(10)} | Entities={entities.most_common(10)} | fn_seps={fn_seps} | hr={hr_tags}")
    print(f"Ligatures={[(f'U+{ord(k):04X}({k})', v) for k, v in ligs.most_common(12)]}")
    print(f"Page markers ⦗⦘={page_markers} | Bracket [N]={bracket_nums} | RepQuotes pages={rep_quote_pages}")
    print(f"Special chars #/@: {hash_at_pages}")
    print(f"Spans: title_only={title_only_pages}, with_extra={span_with_extra}, multi_span={multi_span_pages}, no_level={no_level_spans}, swallowed={len(swallowed_spans)}")
    print(f"Bare unspanned headings={len(bare_headings)} | Multi-number pages={multi_num_pages}")
    print(f"61 Kutub numbering: sum_max={sum_max}, numbered_extracted={total_numbered}, dups={total_dups} ({dup_details}), missing={total_missing}")
    print(f"Unnumbered: isnad={unnum_isnad}, pure_malik={pure_malik_unnum}, standalone_athar={unnum_other_standalone}, mid_sentence_continuations={unnum_other_continuations}")
    print(f"Malik patterns: malik_isnad_openers={malik_isnad_openers}, pure_malik_numbered={pure_malik_num}, trailing_malik={trail_malik_total} (in_proph={trail_malik_in_proph}, >=30w={trail_malik_ge30})")
    print(f"Content signals: prophetic={proph_total}, balagh_proph={balagh_proph}, balagh_nonproph={balagh_nonproph}, ref_stubs={ref_stubs_count}")


if __name__ == "__main__":
    run()
