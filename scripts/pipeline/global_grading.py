from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import difflib
import json
import os
from pathlib import Path
import re
import time
from typing import Any

from scripts.pipeline.common_arabic import format_mukhtalaf_weakeners, normalize_ar
from scripts.pipeline.common_models import (
    BOOK_REPORTS_DIR,
    DroppedHadithRow,
    STAGE_B_DIR,
    STAGED_DIR,
)
from scripts.pipeline.local_dedupe import GRADE_SCORE, _UnionFind, content_tokens
from scripts.pipeline.resolve_kinship_sahabi import is_bare_kinship

try:
    from rapidfuzz import fuzz as _rf_fuzz  # type: ignore

    def _str_ratio(sa: str, sb: str) -> float:
        if sa == sb:
            return 1.0
        return _rf_fuzz.ratio(sa, sb) / 100.0

    HAS_RAPIDFUZZ = True
except Exception:
    HAS_RAPIDFUZZ = False

    def _str_ratio(sa: str, sb: str) -> float:
        if sa == sb:
            return 1.0
        return difflib.SequenceMatcher(None, sa, sb).ratio()


# Calibrated constants from B1 (15a_stage_b_preflight.md)
GLOBAL_SHINGLE_MAX_DF = 600
MIN_SEMANTIC_TOKENS = 4
MAX_WEAKENERS = 3

STRICT_SIM_THRESHOLD = 0.88
STRICT_LEN_RATIO = 0.80
STRICT_MIN_SHARED = 4

INHERIT_SIM_THRESHOLD = 0.80
INHERIT_LEN_RATIO = 0.72
INHERIT_CONTAINMENT = 0.88
INHERIT_MIN_SHARED = 4

RESCUE_SIM_THRESHOLD = 0.85
RESCUE_LEN_RATIO = 0.75
RESCUE_MIN_SHARED = 4

MAJMA_AHMAD_SIM = 0.72
MAJMA_AHMAD_CONTAINMENT = 0.80

B2_GRADED_PATH = STAGE_B_DIR / "b2_graded.jsonl"
B2_QUARANTINE_PATH = STAGE_B_DIR / "b2_quarantine.jsonl"
B2_REPORT_PATH = BOOK_REPORTS_DIR / "15b_stage_b_grading_report.md"

# Explicit Matn fabrication / invalidity verdicts (vs chain-only weakness)
EXPLICIT_MAWDU_MATN_RE = re.compile(
    r"(?<!ليس ب)(?<!غير )(?:موضوع|شبه موضوع|باطل|لا اصل له|كذب مختلق|كذب مفترى|خبر باطل|حديث مكذوب)"
)
EXPLICIT_HADITH_LEVEL_WEAK_RE = re.compile(
    r"(?:حديث ضعيف|حديث منكر|حديث واه|حديث باطل|حديث مكذوب|المتن منكر|منكر المتن|"
    r"لا يصح عن النبي|لم يصح عن النبي|لا يصح في هذا الباب|لا يصح مرفوعا|لا يصح)"
)
CHAIN_ONLY_WEAK_RE = re.compile(
    r"(?:اسناده ضعيف|ضعيف الاسناد|اسناده واه|اسناده منقطع|اسناده مرسل|اسناده معضل|"
    r"اسناده تالف|اسناده هالك|منكر الاسناد|سنده ضعيف|سند ضعيف|فيه ضعف|في اسناده|وفيه\s+\S|"
    r"رجاله.*ضعيف|مجهول|مدلس|منقطع|مرسل|معضل)"
)
BARE_HADITH_WEAK_HEAD_RE = re.compile(
    r"^(?:ضعيف جدا|ضعيف|منكر جدا|منكر|واه|واهي|تالف|متروك|ساقط)\b"
)

# Books where a bare opening verdict like 'ضعيف' / 'منكر' grades the hadith itself (not just chain)
HADITH_LEVEL_VERDICT_BOOKS = frozenset({1363, 117359, 98138, 25794, 1200, 1446})

BOOK_DEFAULT_SCHOLAR: dict[int, str] = {
    1681: "البخاري",
    1727: "مسلم",
    117359: "شعيب الأرنؤوط",
    1363: "شعيب الأرنؤوط",
    829: "النسائي",
    98138: "شعيب الأرنؤوط",
    1699: "مالك",
    25794: "شعيب الأرنؤوط",
    21795: "حسين سليم أسد",
    61: "الهيثمي",
    22804: "محققو المطالب العالية",
    14440: "الألباني",
    1200: "الحاكم",
    1446: "الأعظمي",
}

# Scholar priority ladder for mukhtalaf weakener ranking (lower number = higher priority)
SCHOLAR_PRIORITY_PATTERNS: list[tuple[int, str, re.Pattern[str]]] = [
    (10, "الذهبي", re.compile(r"الذهبي")),
    (20, "الأرنؤوط", re.compile(r"الارن[وو]وط|شعيب")),
    (30, "الألباني", re.compile(r"الالباني")),
    (40, "ابن حجر", re.compile(r"ابن حجر|الحافظ")),
    (50, "الدارقطني", re.compile(r"الدارقطني")),
    (51, "أبو حاتم", re.compile(r"اب[وي] حاتم")),
    (52, "البخاري", re.compile(r"البخاري")),
    (53, "أحمد", re.compile(r"الامام احمد|احمد بن حنبل|ضعفه احمد")),
    (54, "أبو زرعة", re.compile(r"اب[وي] زرعه")),
    (55, "ابن معين", re.compile(r"ابن معين|يحيي بن معين")),
    (56, "النسائي", re.compile(r"النسائي|النسايي")),
    (57, "ابن عدي", re.compile(r"ابن عدي")),
    (58, "العقيلي", re.compile(r"العقيلي")),
    (59, "ابن حبان", re.compile(r"ابن حبان")),
    (60, "الترمذي", re.compile(r"الترمذي")),
    (61, "أبو داود", re.compile(r"اب[وي] داود")),
    (62, "البيهقي", re.compile(r"البيهقي")),
    (65, "الهيثمي", re.compile(r"الهيثمي")),
    (70, "الأعظمي", re.compile(r"الاعظمي")),
    (80, "حسين سليم أسد", re.compile(r"حسين سليم|اسد")),
    (85, "محققو المطالب العالية", re.compile(r"المطالب العاليه")),
]

SAHABI_GENERIC_TOKENS: frozenset[str] = frozenset(
    {
        "عبد",
        "الله",
        "بن",
        "ابن",
        "بنت",
        "ابو",
        "ابي",
        "ابا",
        "ام",
        "عن",
        "من",
        "في",
        "صاحب",
        "اصحاب",
        "رسول",
        "نبي",
        "مومنين",
        "رضي",
        "عنه",
        "عنها",
        "عنهما",
        "عنهم",
        "والد",
        "جد",
        "عم",
        "خاله",
        "امه",
        "ابيه",
        "جده",
        "عمه",
        "امراه",
        "رجل",
        "بعض",
    }
)

# Mutually exclusive famous namesake pairs that share 'عبد الله' or 'جابر'
SAHABI_MUTUAL_EXCLUSIONS: tuple[tuple[str, str], ...] = (
    ("عمر", "عمرو"),
    ("عمر", "عباس"),
    ("عمر", "مسعود"),
    ("عمر", "مغفل"),
    ("عمر", "زبير"),
    ("عمرو", "عباس"),
    ("عمرو", "مسعود"),
    ("عباس", "مسعود"),
    ("سمره", "انصاري"),
)

GRADE_AR_LABEL: dict[str, str] = {
    "sahih": "صحيح",
    "hasan": "حسن",
    "mukhtalaf": "مختلف فيه",
    "unknown": "غير محكوم",
    "daif_consensus": "ضعيف متفق عليه",
}


def narration_class(nt: str) -> str:
    """Decision #4: strict class separation between prophetic, mawquf, and maqtu."""
    if nt in ("marfu", "qudsi", "muallaq"):
        return "prophetic"
    if nt == "mawquf":
        return "mawquf"
    return "maqtu"


def is_sahihayn_immune(rec: dict[str, Any]) -> bool:
    """Decision #3: Connected marfu/qudsi in Bukhari (1681) or Muslim (1727) is immune."""
    return (
        int(rec.get("book_id") or 0) in (1681, 1727)
        and rec.get("narration_type") in ("marfu", "qudsi")
        and rec.get("grade_tier") == "sahih"
    )


def _sahabi_core_tokens(name: str) -> set[str]:
    norm = normalize_ar(name or "")
    if not norm or is_bare_kinship(name):
        return set()
    # Strip contextual parenthetical wrappers while keeping inner name if explicit
    norm = re.sub(r"\b(?:والد|جد|عم|ام|خاله)\s+", " ", norm)
    tokens: set[str] = set()
    for raw_tok in norm.split():
        if len(raw_tok) < 2 or raw_tok in SAHABI_GENERIC_TOKENS:
            continue
        tok = raw_tok[2:] if len(raw_tok) >= 4 and raw_tok.startswith("ال") else raw_tok
        if len(tok) < 2 or tok in SAHABI_GENERIC_TOKENS:
            continue
        tokens.add(tok)
    return tokens


def sahabi_compatible(name_a: str, name_b: str, *, allow_unknown: bool = True) -> bool:
    """Return True if two Sahabi names can plausibly refer to the same Companion."""
    ta = _sahabi_core_tokens(name_a)
    tb = _sahabi_core_tokens(name_b)
    if not ta or not tb:
        return allow_unknown

    # Distinguish famous Abd-Allah / Jabir namesakes cleanly
    for x, y in SAHABI_MUTUAL_EXCLUSIONS:
        if (x in ta and y in tb and y not in ta and x not in tb) or (
            y in ta and x in tb and x not in ta and y not in tb
        ):
            return False

    # Special guard: 'جابر بن سمرة' vs 'جابر بن عبد الله'
    norm_a = normalize_ar(name_a)
    norm_b = normalize_ar(name_b)
    if "جابر" in ta and "جابر" in tb:
        a_sam = "سمره" in norm_a
        b_sam = "سمره" in norm_b
        a_abd = "عبد الله" in norm_a
        b_abd = "عبد الله" in norm_b
        if (a_sam and b_abd) or (b_sam and a_abd):
            return False

    # Special guard: 'عمر بن الخطاب' vs 'عبد الله بن عمر'
    if "عمر" in ta and "عمر" in tb:
        a_ibn = "بن عمر" in norm_a or "ابن عمر" in norm_a
        b_ibn = "بن عمر" in norm_b or "ابن عمر" in norm_b
        a_kh = "خطاب" in norm_a or (norm_a.startswith("عمر") and not a_ibn)
        b_kh = "خطاب" in norm_b or (norm_b.startswith("عمر") and not b_ibn)
        if (a_ibn and b_kh) or (b_ibn and a_kh):
            return False

    return bool(ta & tb)


def classify_dropped_verdict_scope(rec: dict[str, Any]) -> tuple[bool, bool]:
    """Distinguish explicit Matn fabrication / hadith-level weakening from chain-only weakness.

    Returns (is_hadith_level_weak, is_explicit_mawdu_matn):
    - is_explicit_mawdu_matn: unambiguous fabrication/baselessness verdict on the Matn itself.
    - is_hadith_level_weak: explicit verdict weakening the hadith/Matn itself (NOT merely 'إسناده ضعيف').
    """
    bid = int(rec.get("book_id") or 0)
    note = normalize_ar(rec.get("grade_note_ar") or "")
    reason = normalize_ar(rec.get("drop_reason") or "")
    # Primary verdict head (first 180 chars of grade_note_ar + drop_reason)
    head = (note[:180] + " " + reason).strip()
    if not head:
        return False, False

    is_mawdu = bool(EXPLICIT_MAWDU_MATN_RE.search(head))
    if is_mawdu:
        return True, True

    # Explicit hadith/Matn-level weakening phrasing
    if EXPLICIT_HADITH_LEVEL_WEAK_RE.search(head):
        return True, False

    # Chain-only weakness (e.g. 'إسناده ضعيف', 'منقطع', 'رواه الطبراني وفيه فلان ضعيف')
    if CHAIN_ONLY_WEAK_RE.search(head):
        return False, False

    # Bare opening hadith-level verdict in books that separate 'ضعيف' from 'إسناده ضعيف'
    if bid in HADITH_LEVEL_VERDICT_BOOKS and BARE_HADITH_WEAK_HEAD_RE.search(note[:120]):
        return True, False

    return False, False


def _scholar_family_and_priority(label: str) -> tuple[int, str]:
    norm = normalize_ar(label)
    for prio, family, pat in SCHOLAR_PRIORITY_PATTERNS:
        if pat.search(norm):
            return prio, family
    return 90, norm[:40]


def rank_and_cap_weakeners(weakeners: list[str], max_items: int = MAX_WEAKENERS) -> list[str]:
    """Deduplicate weakeners by scholar family, sort by scholarly priority, and cap at <= 3."""
    by_family: dict[str, tuple[int, str]] = {}
    for raw in weakeners:
        cleaned = re.sub(r"\s+", " ", (raw or "")).strip(" ،؛:-")
        if not cleaned:
            continue
        prio, fam = _scholar_family_and_priority(cleaned)
        if fam not in by_family or len(cleaned) > len(by_family[fam][1]):
            by_family[fam] = (prio, cleaned)

    ordered = sorted(by_family.values(), key=lambda x: (x[0], -len(x[1]), x[1]))
    return [lbl for _, lbl in ordered[:max_items]]


def infer_dropped_weakener_label(rec: dict[str, Any]) -> str:
    """Build a crisp scholar + citation label for a dropped record."""
    bid = int(rec.get("book_id") or 0)
    note_norm = normalize_ar(rec.get("grade_note_ar") or "")
    scholar = BOOK_DEFAULT_SCHOLAR.get(bid, rec.get("book_name") or "المحقّق")
    if bid == 1200 and "الذهبي" in note_norm:
        scholar = "الذهبي"
    elif bid == 1446:
        if "الالباني" in note_norm:
            scholar = "الألباني"
        elif "الاعظمي" in note_norm:
            scholar = "الأعظمي"
    elif bid == 1363 and "الترمذي" in note_norm and "الارن" not in note_norm:
        scholar = "الترمذي"

    loc_parts: list[str] = []
    if rec.get("vol"):
        loc_parts.append(f"جـ{rec['vol']}")
    if rec.get("page_num"):
        loc_parts.append(f"ص{rec['page_num']}")
    loc_str = "/".join(loc_parts)
    num_str = f" رقم {rec['hadith_num']}" if rec.get("hadith_num") else ""
    cite = f"{rec.get('book_name', '')} ({loc_str}{num_str})".strip()
    return f"{scholar} في {cite}" if cite else scholar


def _extract_auth_families(auth_text: str) -> set[str]:
    norm = normalize_ar(auth_text or "")
    fams: set[str] = set()
    for _, fam, pat in SCHOLAR_PRIORITY_PATTERNS:
        if pat.search(norm):
            fams.add(fam)
    return fams


def filter_non_self_weakeners(auth_text: str, weakeners: list[str]) -> list[str]:
    """Prevent a scholar family from contradicting their own sahih/hasan verdict across chains."""
    auth_fams = _extract_auth_families(auth_text)
    out: list[str] = []
    for w in weakeners:
        wnorm = normalize_ar(w)
        # Editorial publisher notes (e.g. 'دار المنهاج') on Hakim's chain are NOT cross-book hadith critics
        if "دار المنهاج" in wnorm:
            continue
        _, wfam = _scholar_family_and_priority(w)
        if wfam in auth_fams:
            continue
        out.append(w)
    return out


def is_kept_mukhtalaf_hadith_level(rec: dict[str, Any]) -> bool:
    """Return True only when a kept mukhtalaf record reflects a hadith-level (not chain-only) conflict.

    Prevents chain-only footnotes on Mustadrak/Ibn Khuzaymah/Majma'/Tirmidhi chains from falsely
    downgrading a completely independent sahih/hasan chain in another book!
    """
    bid = int(rec.get("book_id") or 0)
    # Majma' al-Zawa'id non-Ahmad-only narrator notes grade Tabarani/Bazzar/Abu Ya'la chains only
    if bid == 61 and not rec.get("is_ahmad_only_in_majma"):
        return False
    # Check if every weakener is purely publisher/chain-only editorial remark
    weaks = rec.get("grade_weakened_list") or []
    if weaks and all(
        "دار المنهاج" in normalize_ar(w)
        or "الهيثمي" in normalize_ar(w)
        or "ت خزيمه" in normalize_ar(w)
        for w in weaks
    ):
        # For Ibn Khuzaymah (1446) notes, allow cross-book propagation ONLY if explicit hadith-level weakening
        is_hl, _ = classify_dropped_verdict_scope(rec)
        return is_hl and not all("دار المنهاج" in normalize_ar(w) or "الهيثمي" in normalize_ar(w) for w in weaks)
    is_hl, _ = classify_dropped_verdict_scope(rec)
    return is_hl


def normalize_mukhtalaf_record(rec: dict[str, Any]) -> None:
    """Enforce strict mukhtalaf invariants: non-empty authenticator and 1..3 prioritized weakeners."""
    if rec.get("grade_tier") != "mukhtalaf":
        return
    bid = int(rec.get("book_id") or 0)
    if not (rec.get("grade_authenticated_by") or "").strip():
        rec["grade_authenticated_by"] = BOOK_DEFAULT_SCHOLAR.get(bid, rec.get("book_name") or "مصحّح")

    raw_list = list(rec.get("grade_weakened_list") or [])
    ranked = rank_and_cap_weakeners(raw_list, max_items=MAX_WEAKENERS)
    if not ranked:
        # Infer weakener from grade_note_ar or default book critic
        note = normalize_ar(rec.get("grade_note_ar") or "")
        inferred = ""
        for _, fam, pat in SCHOLAR_PRIORITY_PATTERNS:
            if pat.search(note):
                inferred = fam
                break
        if not inferred:
            inferred = BOOK_DEFAULT_SCHOLAR.get(bid, "المحقّق")
        ranked = [inferred]
    rec["grade_weakened_list"] = ranked


def fast_pair_metrics(
    toks_a: list[str],
    set_a: frozenset[str],
    sorted_a: str,
    toks_b: list[str],
    set_b: frozenset[str],
    sorted_b: str,
) -> tuple[float, float, float, int]:
    """Fast (similarity, length_ratio, containment, shared_unique_tokens) using rapidfuzz."""
    if not set_a or not set_b:
        return 0.0, 0.0, 0.0, 0
    shared = len(set_a & set_b)
    if shared == 0:
        return 0.0, 0.0, 0.0, 0
    la, lb = len(toks_a), len(toks_b)
    length_ratio = (la / lb) if la <= lb else (lb / la)
    min_set = len(set_a) if len(set_a) <= len(set_b) else len(set_b)
    containment = shared / min_set
    jaccard = shared / (len(set_a) + len(set_b) - shared)
    if jaccard >= 0.40 or containment >= 0.70:
        sim = max(jaccard, _str_ratio(sorted_a, sorted_b))
    else:
        sim = jaccard
    return sim, length_ratio, containment, shared


def _build_3gram_index(
    tok_lists: list[list[str]],
    *,
    indices: list[int] | None = None,
) -> dict[tuple[str, str, str], list[int]]:
    inv: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    iter_idxs = indices if indices is not None else range(len(tok_lists))
    for idx in iter_idxs:
        toks = tok_lists[idx]
        if len(toks) < 3:
            continue
        seen_local: set[tuple[str, str, str]] = set()
        for j in range(len(toks) - 2):
            sh = (toks[j], toks[j + 1], toks[j + 2])
            if sh not in seen_local:
                seen_local.add(sh)
                inv[sh].append(idx)
    return inv


def _query_3gram_candidates(
    toks: list[str],
    inverted: dict[tuple[str, str, str], list[int]],
    *,
    max_df: int = GLOBAL_SHINGLE_MAX_DF,
    min_hits: int = 2,
    exclude_idx: int | None = None,
) -> list[int]:
    if len(toks) < 3:
        return []
    hits: Counter[int] = Counter()
    seen_local: set[tuple[str, str, str]] = set()
    for j in range(len(toks) - 2):
        sh = (toks[j], toks[j + 1], toks[j + 2])
        if sh in seen_local:
            continue
        seen_local.add(sh)
        postings = inverted.get(sh)
        if not postings or len(postings) > max_df:
            continue
        for idx in postings:
            if idx != exclude_idx:
                hits[idx] += 1
    return [idx for idx, cnt in hits.items() if cnt >= min_hits]


def _extract_candidate_pairs_from_inverted(
    inverted: dict[tuple[str, str, str], list[int]],
    *,
    max_df: int = GLOBAL_SHINGLE_MAX_DF,
) -> list[tuple[int, int]]:
    shift = 20
    mask = (1 << shift) - 1
    once: set[int] = set()
    multi: set[int] = set()
    for postings in inverted.values():
        plen = len(postings)
        if plen < 2 or plen > max_df:
            continue
        for i in range(plen - 1):
            a_hi = postings[i] << shift
            for j in range(i + 1, plen):
                k = a_hi | postings[j]
                if k in multi:
                    continue
                if k in once:
                    multi.add(k)
                else:
                    once.add(k)
    return [(k >> shift, k & mask) for k in multi]


def _snippet(s: str, limit: int = 105) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= limit else s[:limit] + "…"


def _format_cite(rec: dict[str, Any]) -> str:
    vol = f"جـ{rec['vol']}/" if rec.get("vol") else ""
    pg = f"ص{rec['page_num']}" if rec.get("page_num") else ""
    hn = f" رقم {rec['hadith_num']}" if rec.get("hadith_num") else ""
    loc = f"({vol}{pg}{hn})".replace("()", "").strip()
    return f"{rec.get('book_name', '')} {loc}".strip()


def _to_dropped_row(
    rec: dict[str, Any],
    *,
    drop_reason: str | None = None,
    grade_note_ar: str | None = None,
    rescued_by_matn_hash: str | None = None,
) -> DroppedHadithRow:
    return DroppedHadithRow(
        book_id=int(rec["book_id"]),
        hadith_num=rec.get("hadith_num"),
        hadith_num_int=rec.get("hadith_num_int"),
        vol=rec.get("vol"),
        page_num=rec.get("page_num"),
        chapter_ar=rec.get("chapter_ar") or "",
        sahabi_name=rec.get("sahabi_name") or "",
        matn_original=rec.get("matn_original") or "",
        matn_clean=rec.get("matn_clean") or "",
        matn_hash=rec.get("matn_hash") or "",
        narration_type=rec.get("narration_type") or "marfu",
        drop_reason=drop_reason if drop_reason is not None else (rec.get("drop_reason") or ""),
        grade_note_ar=grade_note_ar if grade_note_ar is not None else (rec.get("grade_note_ar") or ""),
        raw_footnote=rec.get("raw_footnote") or "",
        rescue_checked=1,
        rescued_into_hadith_id=None,
        rescued_by_matn_hash=rescued_by_matn_hash,
    )


@dataclass(slots=True)
class B2Result:
    graded: list[dict[str, Any]]
    quarantine: list[DroppedHadithRow]
    stats: dict[str, Any]
    samples: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


def run_global_grading_on_records(
    kept_in: list[dict[str, Any]],
    dropped_in: list[dict[str, Any]],
) -> B2Result:
    """Pure in-memory Stage B2 engine (B2.1 -> B2.5) — callable by CLI and unit tests alike."""
    t0 = time.perf_counter()

    # Work on shallow copies so input lists are never mutated unexpectedly
    kept: list[dict[str, Any]] = [
        {**r, "grade_weakened_list": list(r.get("grade_weakened_list") or [])} for r in kept_in
    ]
    dropped: list[dict[str, Any]] = [dict(r) for r in dropped_in]

    n_kept = len(kept)
    n_drop = len(dropped)

    # Track per-book initial snapshot for report
    init_by_book: dict[int, dict[str, Any]] = {}
    for r in kept:
        bid = int(r["book_id"])
        st = init_by_book.setdefault(
            bid,
            {
                "book_id": bid,
                "book_name": r.get("book_name") or str(bid),
                "tier": int(r.get("tier") or 1),
                "kept_in": 0,
                "drop_in": 0,
                "unk_in": 0,
                "mukh_in": 0,
            },
        )
        st["kept_in"] += 1
        if r["grade_tier"] == "unknown":
            st["unk_in"] += 1
        elif r["grade_tier"] == "mukhtalaf":
            st["mukh_in"] += 1
    for r in dropped:
        bid = int(r["book_id"])
        st = init_by_book.setdefault(
            bid,
            {
                "book_id": bid,
                "book_name": r.get("book_name") or str(bid),
                "tier": int(r.get("tier") or 1),
                "kept_in": 0,
                "drop_in": 0,
                "unk_in": 0,
                "mukh_in": 0,
            },
        )
        st["drop_in"] += 1

    # --- B2.1: Precompute semantic tokens, sets, sorted strings, hashes & 3-gram indexes ---
    k_toks = [content_tokens(r.get("matn_clean") or "") for r in kept]
    k_sets = [frozenset(tl) for tl in k_toks]
    k_sorted = [" ".join(sorted(tl)) for tl in k_toks]
    k_cls = [narration_class(r.get("narration_type") or "marfu") for r in kept]

    d_toks = [content_tokens(r.get("matn_clean") or "") for r in dropped]
    d_sets = [frozenset(tl) for tl in d_toks]
    d_sorted = [" ".join(sorted(tl)) for tl in d_toks]
    d_cls = [narration_class(r.get("narration_type") or "marfu") for r in dropped]
    d_verdict_scope = [classify_dropped_verdict_scope(r) for r in dropped]

    k_by_hash: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(kept):
        if len(k_toks[i]) >= MIN_SEMANTIC_TOKENS and r.get("matn_hash"):
            k_by_hash[r["matn_hash"]].append(i)

    d_by_hash: dict[str, list[int]] = defaultdict(list)
    for di, r in enumerate(dropped):
        if len(d_toks[di]) >= MIN_SEMANTIC_TOKENS and r.get("matn_hash"):
            d_by_hash[r["matn_hash"]].append(di)

    k_inverted = _build_3gram_index(k_toks)
    d_inverted = _build_3gram_index(d_toks)

    # Track rescue status of each input dropped record
    dropped_rescued_hash: list[str | None] = [None] * n_drop
    dropped_rescue_note: list[str] = [""] * n_drop

    # Audit sample buckets
    samples: dict[str, list[dict[str, Any]]] = {
        "inherited": [],
        "majma_rescue": [],
        "quarantine_rescued": [],
        "quarantine_unrescued": [],
        "inherited_mawdu": [],
        "chain_weak_warnings": [],
        "reconciled_mukhtalaf": [],
        "sahihayn_immunity": [],
    }

    # --- B2.2: Reconcile Majma' al-Zawa'id `is_ahmad_only_in_majma` (Decision #5) ---
    ahmad_k_idxs = [i for i, r in enumerate(kept) if int(r["book_id"]) == 25794]
    ahmad_k_by_hash: dict[str, list[int]] = defaultdict(list)
    for i in ahmad_k_idxs:
        if len(k_toks[i]) >= MIN_SEMANTIC_TOKENS and kept[i].get("matn_hash"):
            ahmad_k_by_hash[kept[i]["matn_hash"]].append(i)
    ahmad_k_inv = _build_3gram_index(k_toks, indices=ahmad_k_idxs)

    ahmad_d_idxs = [di for di, r in enumerate(dropped) if int(r["book_id"]) == 25794]
    ahmad_d_by_hash: dict[str, list[int]] = defaultdict(list)
    for di in ahmad_d_idxs:
        if len(d_toks[di]) >= MIN_SEMANTIC_TOKENS and dropped[di].get("matn_hash"):
            ahmad_d_by_hash[dropped[di]["matn_hash"]].append(di)
    ahmad_d_inv = _build_3gram_index(d_toks, indices=ahmad_d_idxs)

    majma_ao_fold = 0
    majma_ao_rescue = 0
    majma_ao_unmatched = 0
    majma_ao_total = 0

    for mi, r in enumerate(kept):
        if int(r["book_id"]) != 61 or not r.get("is_ahmad_only_in_majma"):
            continue
        majma_ao_total += 1
        mt, ms, msort, mcls = k_toks[mi], k_sets[mi], k_sorted[mi], k_cls[mi]
        mhash = r.get("matn_hash") or ""

        # 1) Try matching against Ahmad KEPT
        best_ak: tuple[tuple[int, int, int, float, float], int] | None = None
        cand_ak: set[int] = set(ahmad_k_by_hash.get(mhash, ()))
        if len(mt) >= 3:
            cand_ak.update(_query_3gram_candidates(mt, ahmad_k_inv, min_hits=2))
        for ai in cand_ak:
            exact = 1 if (mhash and mhash == kept[ai].get("matn_hash") and len(mt) >= MIN_SEMANTIC_TOKENS) else 0
            same_c = 1 if k_cls[ai] == mcls else 0
            sim, lr, cont, sh = fast_pair_metrics(mt, ms, msort, k_toks[ai], k_sets[ai], k_sorted[ai])
            if not exact:
                if not same_c and sim < 0.85:
                    continue
                if not (sim >= MAJMA_AHMAD_SIM or (cont >= MAJMA_AHMAD_CONTAINMENT and sh >= 4)):
                    continue
            sah_ok = 1 if sahabi_compatible(r.get("sahabi_name") or "", kept[ai].get("sahabi_name") or "") else 0
            key = (exact, same_c, sah_ok, sim, cont)
            if best_ak is None or key > best_ak[0]:
                best_ak = (key, ai)

        if best_ak is not None:
            ai = best_ak[1]
            target = kept[ai]
            majma_ao_fold += 1
            r["b2_fold_into_target"] = {
                "book_id": 25794,
                "hadith_num": target.get("hadith_num"),
                "vol": target.get("vol"),
                "page_num": target.get("page_num"),
                "relation": "تفرد أحمد في المجمع",
            }
            r["b2_majma_ao_status"] = "fold"
            r["b2_grading_source"] = "majma_ahmad_fold"
            haythami_note = (r.get("grade_note_ar") or "").strip()
            if haythami_note and "مجمع الزوائد" not in (target.get("grade_note_ar") or ""):
                sep = " | " if (target.get("grade_note_ar") or "").strip() else ""
                target["grade_note_ar"] = (
                    f"{target.get('grade_note_ar', '')}{sep}الهيثمي ({_format_cite(r)}): {_snippet(haythami_note, 90)}"
                )
            if target["grade_tier"] == "unknown" and r["grade_tier"] in ("sahih", "hasan", "mukhtalaf"):
                target["grade_tier"] = r["grade_tier"]
                if r.get("grade_authenticated_by"):
                    target["grade_authenticated_by"] = r["grade_authenticated_by"]
                if r["grade_tier"] == "mukhtalaf":
                    target["grade_weakened_list"] = rank_and_cap_weakeners(
                        list(r.get("grade_weakened_list") or [])
                    )
                target["b2_grading_source"] = "inherited_from_majma_fold"
            continue

        # 2) Try matching against Ahmad DROPPED -> Decision #5 RESCUE as mukhtalaf!
        best_ad: tuple[tuple[int, int, int, float, float], int] | None = None
        cand_ad: set[int] = set(ahmad_d_by_hash.get(mhash, ()))
        if len(mt) >= 3:
            cand_ad.update(_query_3gram_candidates(mt, ahmad_d_inv, min_hits=2))
        for di in cand_ad:
            exact = 1 if (mhash and mhash == dropped[di].get("matn_hash") and len(mt) >= MIN_SEMANTIC_TOKENS) else 0
            same_c = 1 if d_cls[di] == mcls else 0
            sim, lr, cont, sh = fast_pair_metrics(mt, ms, msort, d_toks[di], d_sets[di], d_sorted[di])
            if not exact:
                if not same_c and sim < 0.85:
                    continue
                if not (sim >= MAJMA_AHMAD_SIM or (cont >= MAJMA_AHMAD_CONTAINMENT and sh >= 4)):
                    continue
            sah_ok = 1 if sahabi_compatible(r.get("sahabi_name") or "", dropped[di].get("sahabi_name") or "") else 0
            key = (exact, same_c, sah_ok, sim, cont)
            if best_ad is None or key > best_ad[0]:
                best_ad = (key, di)

        if best_ad is not None:
            di = best_ad[1]
            ad = dropped[di]
            majma_ao_rescue += 1

            haythami_cite = f"الهيثمي في {_format_cite(r)}"
            arnaut_cite = infer_dropped_weakener_label(ad)

            r["grade_tier"] = "mukhtalaf"
            cur_auth = (r.get("grade_authenticated_by") or "").strip()
            if not cur_auth or cur_auth in ("الهيثمي", "مجمع الزوائد"):
                r["grade_authenticated_by"] = haythami_cite
            elif "مجمع الزوائد" not in cur_auth:
                r["grade_authenticated_by"] = f"{cur_auth} ({_format_cite(r)})"

            r["grade_weakened_list"] = rank_and_cap_weakeners(
                [arnaut_cite] + list(r.get("grade_weakened_list") or [])
            )
            ad_note = _snippet(ad.get("grade_note_ar") or ad.get("drop_reason") or "إسناده ضعيف", 85)
            sep = " | " if (r.get("grade_note_ar") or "").strip() else ""
            r["grade_note_ar"] = (
                f"{r.get('grade_note_ar', '')}{sep}أصله في {_format_cite(ad)}: {ad_note} (مختلف فيه — الحكم للباحث)"
            )
            r["b2_majma_ao_status"] = "rescue_mukhtalaf"
            r["b2_grading_source"] = "majma_ahmad_rescue_mukhtalaf"

            # Mark Ahmad dropped record as rescued via Majma' mukhtalaf
            dropped_rescued_hash[di] = r.get("matn_hash") or None
            dropped_rescue_note[di] = f"أُنقِذ كـ mukhtalaf عبر {_format_cite(r)}"

            if len(samples["majma_rescue"]) < 12:
                samples["majma_rescue"].append(
                    {
                        "majma_cite": _format_cite(r),
                        "ahmad_cite": _format_cite(ad),
                        "auth": r["grade_authenticated_by"],
                        "weak": format_mukhtalaf_weakeners(r["grade_weakened_list"]),
                        "sim": round(best_ad[0][3], 3),
                        "snippet": _snippet(r.get("matn_original") or "", 95),
                    }
                )
            continue

        # 3) Unmatched -> keep intact safely!
        majma_ao_unmatched += 1
        r["b2_majma_ao_status"] = "unmatched_kept"
        r["b2_grading_source"] = "majma_ahmad_unmatched_kept"

    # --- B2.4: Sahihayn Immunity (Decision #3) & Non-Sahihayn Cross-Book Reconciliation ---
    # Build strict equivalence groups across ALL kept records (same narration_class, >= 4 content tokens)
    uf = _UnionFind(n_kept)
    for idxs in k_by_hash.values():
        if len(idxs) < 2:
            continue
        by_cls: dict[str, list[int]] = defaultdict(list)
        for i in idxs:
            by_cls[k_cls[i]].append(i)
        for g in by_cls.values():
            if len(g) > 1:
                first = g[0]
                for other in g[1:]:
                    uf.union(first, other)

    cand_pairs = _extract_candidate_pairs_from_inverted(k_inverted, max_df=GLOBAL_SHINGLE_MAX_DF)
    for a, b in cand_pairs:
        if uf.find(a) == uf.find(b):
            continue
        if k_cls[a] != k_cls[b]:
            continue
        la, lb = len(k_toks[a]), len(k_toks[b])
        if la < MIN_SEMANTIC_TOKENS or lb < MIN_SEMANTIC_TOKENS:
            continue
        len_ratio = (la / lb) if la <= lb else (lb / la)
        if len_ratio < STRICT_LEN_RATIO:
            continue
        sim, lr, _, sh = fast_pair_metrics(
            k_toks[a], k_sets[a], k_sorted[a], k_toks[b], k_sets[b], k_sorted[b]
        )
        if sim >= STRICT_SIM_THRESHOLD and lr >= STRICT_LEN_RATIO and sh >= STRICT_MIN_SHARED:
            uf.union(a, b)

    strict_groups: dict[int, list[int]] = defaultdict(list)
    for i in range(n_kept):
        strict_groups[uf.find(i)].append(i)

    sahihayn_immune_applied = 0
    reconciled_mukhtalaf_count = 0

    for members in strict_groups.values():
        # Step A: Check Sahihayn Immunity (Decision #3)
        immune_members = [i for i in members if is_sahihayn_immune(kept[i])]
        if immune_members:
            rep_imm = sorted(
                immune_members,
                key=lambda idx: (int(kept[idx]["authority_weight"]), kept[idx].get("matn_word_count") or 0),
                reverse=True,
            )[0]
            imm_rec = kept[rep_imm]
            for i in members:
                if i in immune_members:
                    # Strictly enforce immunity
                    kept[i]["grade_tier"] = "sahih"
                    kept[i]["grade_weakened_list"] = []
                    continue
                # Only upgrade strictly matching peers (guard against transitive drift!)
                if len(k_toks[i]) >= MIN_SEMANTIC_TOKENS:
                    sim, lr, _, sh = fast_pair_metrics(
                        k_toks[rep_imm],
                        k_sets[rep_imm],
                        k_sorted[rep_imm],
                        k_toks[i],
                        k_sets[i],
                        k_sorted[i],
                    )
                    if not (
                        (kept[i].get("matn_hash") == imm_rec.get("matn_hash"))
                        or (sim >= 0.84 and lr >= 0.78 and sh >= STRICT_MIN_SHARED)
                    ):
                        continue
                old_g = kept[i]["grade_tier"]
                if old_g in ("mukhtalaf", "hasan", "unknown"):
                    if old_g == "mukhtalaf":
                        sahihayn_immune_applied += 1
                        if len(samples["sahihayn_immunity"]) < 6:
                            samples["sahihayn_immunity"].append(
                                {
                                    "sahihayn_cite": _format_cite(imm_rec),
                                    "other_cite": _format_cite(kept[i]),
                                    "other_old_grade": old_g,
                                    "snippet": _snippet(imm_rec.get("matn_original") or "", 95),
                                }
                            )
                    kept[i]["grade_tier"] = "sahih"
                    kept[i]["grade_authenticated_by"] = imm_rec.get("grade_authenticated_by") or BOOK_DEFAULT_SCHOLAR[
                        int(imm_rec["book_id"])
                    ]
                    kept[i]["grade_weakened_list"] = []
                    sep = " | " if (kept[i].get("grade_note_ar") or "").strip() else ""
                    kept[i]["grade_note_ar"] = (
                        f"{kept[i].get('grade_note_ar', '')}{sep}حصانة الصحيحين: متنه صحيح في {_format_cite(imm_rec)}"
                    )
                    kept[i]["b2_grading_source"] = "sahihayn_immune"
            continue

        # Step B: Non-Sahihayn strict group -> check for genuine cross-book hadith-level conflicts
        # Applying User's Approved Rule:
        # - Chain-only weakness in dropped ('إسناده ضعيف' / Tabarani weak narrator) NEVER downgrades a sahih/hasan peer!
        # - Only explicit HADITH/MATN-level weakness (same Sahabi) or an authoritative non-Majma' mukhtalaf triggers mukhtalaf.
        if len(members) == 1:
            idx = members[0]
            r = kept[idx]
            if r["grade_tier"] in ("sahih", "hasan") and len(k_toks[idx]) >= MIN_SEMANTIC_TOKENS:
                # Check if a strict matching DROPPED record from another book has explicit HADITH-level weakening
                # with compatible Sahabi
                cand_d: set[int] = set(d_by_hash.get(r.get("matn_hash") or "", ()))
                cand_d.update(_query_3gram_candidates(k_toks[idx], d_inverted, min_hits=2))
                hadith_weakeners: list[str] = []
                for di in cand_d:
                    if int(dropped[di]["book_id"]) == int(r["book_id"]):
                        continue
                    if d_cls[di] != k_cls[idx]:
                        continue
                    is_hl_weak, _ = d_verdict_scope[di]
                    if not is_hl_weak:
                        continue
                    if not sahabi_compatible(
                        r.get("sahabi_name") or "", dropped[di].get("sahabi_name") or "", allow_unknown=False
                    ):
                        continue
                    exact = (r.get("matn_hash") or "") == (dropped[di].get("matn_hash") or "")
                    sim, lr, _, sh = fast_pair_metrics(
                        k_toks[idx], k_sets[idx], k_sorted[idx], d_toks[di], d_sets[di], d_sorted[di]
                    )
                    if exact or (sim >= STRICT_SIM_THRESHOLD and lr >= STRICT_LEN_RATIO and sh >= STRICT_MIN_SHARED):
                        hadith_weakeners.append(infer_dropped_weakener_label(dropped[di]))
                if hadith_weakeners:
                    filtered_w = rank_and_cap_weakeners(
                        filter_non_self_weakeners(
                            r.get("grade_authenticated_by") or BOOK_DEFAULT_SCHOLAR.get(int(r["book_id"]), ""),
                            hadith_weakeners,
                        )
                    )
                    if filtered_w:
                        old_g = r["grade_tier"]
                        r["grade_tier"] = "mukhtalaf"
                        r["grade_weakened_list"] = rank_and_cap_weakeners(
                            list(r.get("grade_weakened_list") or []) + filtered_w
                        )
                        sep = " | " if (r.get("grade_note_ar") or "").strip() else ""
                        r["grade_note_ar"] = (
                            f"{r.get('grade_note_ar', '')}{sep}مختلف فيه عبر الكتب (ضعّف الحديث: "
                            f"{format_mukhtalaf_weakeners(r['grade_weakened_list'])})"
                        )
                        r["b2_grading_source"] = "reconciled_mukhtalaf"
                        reconciled_mukhtalaf_count += 1
                        if len(samples["reconciled_mukhtalaf"]) < 10:
                            samples["reconciled_mukhtalaf"].append(
                                {
                                    "cite": _format_cite(r),
                                    "old_grade": old_g,
                                    "auth": r.get("grade_authenticated_by") or "",
                                    "weak": format_mukhtalaf_weakeners(r["grade_weakened_list"]),
                                    "snippet": _snippet(r.get("matn_original") or "", 95),
                                }
                            )
            continue

        # Multi-member non-Sahihayn strict group
        graded_m = [i for i in members if kept[i]["grade_tier"] in ("sahih", "hasan", "mukhtalaf")]
        if not graded_m:
            continue

        # Collect ONLY genuine hadith-level weakeners (never chain-only remarks from other books!)
        group_weakeners: list[str] = []
        for i in graded_m:
            if kept[i]["grade_tier"] == "mukhtalaf" and is_kept_mukhtalaf_hadith_level(kept[i]):
                group_weakeners.extend(kept[i].get("grade_weakened_list") or [])

        # Also check dropped records with explicit HADITH-level weakness & compatible Sahabi
        rep_i = sorted(
            graded_m,
            key=lambda idx: (GRADE_SCORE.get(kept[idx]["grade_tier"], 0), int(kept[idx]["authority_weight"])),
            reverse=True,
        )[0]
        if len(k_toks[rep_i]) >= MIN_SEMANTIC_TOKENS:
            cand_d = set(d_by_hash.get(kept[rep_i].get("matn_hash") or "", ()))
            cand_d.update(_query_3gram_candidates(k_toks[rep_i], d_inverted, min_hits=2))
            group_books = {int(kept[i]["book_id"]) for i in graded_m}
            for di in cand_d:
                if int(dropped[di]["book_id"]) in group_books:
                    continue
                if d_cls[di] != k_cls[rep_i]:
                    continue
                is_hl_weak, _ = d_verdict_scope[di]
                if not is_hl_weak:
                    continue
                if not sahabi_compatible(
                    kept[rep_i].get("sahabi_name") or "",
                    dropped[di].get("sahabi_name") or "",
                    allow_unknown=False,
                ):
                    continue
                exact = (kept[rep_i].get("matn_hash") or "") == (dropped[di].get("matn_hash") or "")
                sim, lr, _, sh = fast_pair_metrics(
                    k_toks[rep_i], k_sets[rep_i], k_sorted[rep_i], d_toks[di], d_sets[di], d_sorted[di]
                )
                if exact or (sim >= STRICT_SIM_THRESHOLD and lr >= STRICT_LEN_RATIO and sh >= STRICT_MIN_SHARED):
                    group_weakeners.append(infer_dropped_weakener_label(dropped[di]))

        ranked_weakeners = rank_and_cap_weakeners(group_weakeners)
        if ranked_weakeners:
            # Propagate ONLY genuine non-self-contradicting hadith-level weakeners
            best_auth_rec = kept[rep_i]
            best_auth = (best_auth_rec.get("grade_authenticated_by") or "").strip() or BOOK_DEFAULT_SCHOLAR.get(
                int(best_auth_rec["book_id"]), best_auth_rec.get("book_name") or ""
            )
            for i in graded_m:
                r = kept[i]
                if r["grade_tier"] in ("sahih", "hasan"):
                    r_auth = (r.get("grade_authenticated_by") or "").strip() or BOOK_DEFAULT_SCHOLAR.get(
                        int(r["book_id"]), r.get("book_name") or ""
                    )
                    effective_w = rank_and_cap_weakeners(filter_non_self_weakeners(r_auth, ranked_weakeners))
                    if not effective_w:
                        continue
                    old_g = r["grade_tier"]
                    r["grade_tier"] = "mukhtalaf"
                    if not (r.get("grade_authenticated_by") or "").strip():
                        r["grade_authenticated_by"] = best_auth
                    r["grade_weakened_list"] = effective_w
                    sep = " | " if (r.get("grade_note_ar") or "").strip() else ""
                    r["grade_note_ar"] = (
                        f"{r.get('grade_note_ar', '')}{sep}مختلف فيه عبر الكتب (ضعّف الحديث: "
                        f"{format_mukhtalaf_weakeners(effective_w)})"
                    )
                    r["b2_grading_source"] = "reconciled_mukhtalaf"
                    reconciled_mukhtalaf_count += 1
                    if len(samples["reconciled_mukhtalaf"]) < 10:
                        samples["reconciled_mukhtalaf"].append(
                            {
                                "cite": _format_cite(r),
                                "old_grade": old_g,
                                "auth": r.get("grade_authenticated_by") or "",
                                "weak": format_mukhtalaf_weakeners(effective_w),
                                "snippet": _snippet(r.get("matn_original") or "", 95),
                            }
                        )
                elif r["grade_tier"] == "mukhtalaf":
                    r["grade_weakened_list"] = rank_and_cap_weakeners(
                        list(r.get("grade_weakened_list") or []) + ranked_weakeners
                    )

    # --- B2.5: Unknown Grade Inheritance (Decision #2 + Chain-vs-Matn Safety Guard) ---
    # Index currently graded kept records by matn_hash for O(1) lookup
    graded_by_hash: dict[str, list[int]] = defaultdict(list)
    short_graded_by_hash: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(kept):
        if r["grade_tier"] in ("sahih", "hasan", "mukhtalaf") and r.get("matn_hash"):
            if len(k_toks[i]) >= MIN_SEMANTIC_TOKENS:
                graded_by_hash[r["matn_hash"]].append(i)
            else:
                short_graded_by_hash[r["matn_hash"]].append(i)

    inherited_total = 0
    inherited_by_book: Counter[int] = Counter()
    chain_weak_warnings_count = 0
    quarantined_from_unknown_idxs: set[int] = set()
    extra_quarantine_rows: list[DroppedHadithRow] = []

    for ui, r in enumerate(kept):
        if r["grade_tier"] != "unknown":
            continue
        ut, us, usort, ucls = k_toks[ui], k_sets[ui], k_sorted[ui], k_cls[ui]
        uhash = r.get("matn_hash") or ""

        # 1) Search graded peers across all 14 books (same narration_class)
        best_peer: tuple[tuple[int, int, int, int, float, float], int] | None = None
        if len(ut) < MIN_SEMANTIC_TOKENS:
            # Strict short-Matn guard: exact hash + same narration_type + compatible Sahabi ONLY
            for pi in short_graded_by_hash.get(uhash, ()):
                if pi == ui:
                    continue
                if kept[pi]["narration_type"] != r["narration_type"]:
                    continue
                if not sahabi_compatible(
                    r.get("sahabi_name") or "", kept[pi].get("sahabi_name") or "", allow_unknown=False
                ):
                    continue
                key = (
                    1 if is_sahihayn_immune(kept[pi]) else 0,
                    1 if not kept[pi].get("b2_grading_source") else 0,
                    GRADE_SCORE.get(kept[pi]["grade_tier"], 0),
                    int(kept[pi]["authority_weight"]),
                    1,
                    1.0,
                    1.0,
                )
                if best_peer is None or key > best_peer[0]:
                    best_peer = (key, pi)
        else:
            cand_p: set[int] = set(graded_by_hash.get(uhash, ()))
            cand_p.update(_query_3gram_candidates(ut, k_inverted, min_hits=2, exclude_idx=ui))
            for pi in cand_p:
                if pi == ui:
                    continue
                pr = kept[pi]
                if pr["grade_tier"] not in ("sahih", "hasan", "mukhtalaf"):
                    continue
                if k_cls[pi] != ucls:
                    continue
                if len(k_toks[pi]) < MIN_SEMANTIC_TOKENS:
                    continue
                exact = 1 if (uhash and uhash == pr.get("matn_hash")) else 0
                sim, lr, cont, sh = fast_pair_metrics(ut, us, usort, k_toks[pi], k_sets[pi], k_sorted[pi])
                if not exact:
                    ok_sim = sim >= INHERIT_SIM_THRESHOLD and lr >= INHERIT_LEN_RATIO and sh >= INHERIT_MIN_SHARED
                    # Containment inheritance ONLY when unknown text is contained inside peer (NOT much longer!)
                    ok_cont = (
                        cont >= INHERIT_CONTAINMENT
                        and len(ut) >= 5
                        and len(ut) <= len(k_toks[pi]) * 1.15
                        and sh >= 5
                        and (
                            sahabi_compatible(r.get("sahabi_name") or "", pr.get("sahabi_name") or "")
                            or sh >= 8
                        )
                    )
                    if not (ok_sim or ok_cont):
                        continue
                sah_ok = 1 if sahabi_compatible(r.get("sahabi_name") or "", pr.get("sahabi_name") or "") else 0
                orig_source = 1 if not pr.get("b2_grading_source") else 0
                key = (
                    1 if is_sahihayn_immune(pr) else 0,
                    orig_source,
                    GRADE_SCORE.get(pr["grade_tier"], 0),
                    int(pr["authority_weight"]),
                    sah_ok,
                    sim,
                    cont,
                )
                if best_peer is None or key > best_peer[0]:
                    best_peer = (key, pi)

        if best_peer is not None:
            pi = best_peer[1]
            pr = kept[pi]
            r["grade_tier"] = pr["grade_tier"]
            r["grade_authenticated_by"] = (
                pr.get("grade_authenticated_by") or BOOK_DEFAULT_SCHOLAR.get(int(pr["book_id"]), pr["book_name"])
            )
            if pr["grade_tier"] == "mukhtalaf":
                r["grade_weakened_list"] = rank_and_cap_weakeners(list(pr.get("grade_weakened_list") or []))
            else:
                r["grade_weakened_list"] = []
            g_ar = GRADE_AR_LABEL.get(pr["grade_tier"], pr["grade_tier"])
            sep = " | " if (r.get("grade_note_ar") or "").strip() else ""
            r["grade_note_ar"] = (
                f"{r.get('grade_note_ar', '')}{sep}ورث الحكم ({g_ar}) من {_format_cite(pr)}"
            )
            r["b2_grading_source"] = "inherited_from_peer"
            inherited_total += 1
            inherited_by_book[int(r["book_id"])] += 1

            # Stratified book-diverse audit sample collection (max 2 per book, up to 3 for Nasa'i 829)
            bid_u = int(r["book_id"])
            seen_books = Counter(s["book_id"] for s in samples["inherited"])
            cap_for_book = 3 if bid_u == 829 else 2
            if seen_books[bid_u] < cap_for_book and len(samples["inherited"]) < 14:
                samples["inherited"].append(
                    {
                        "book_id": bid_u,
                        "unknown_cite": _format_cite(r),
                        "peer_cite": _format_cite(pr),
                        "grade": pr["grade_tier"],
                        "sim": round(best_peer[0][5], 3),
                        "snippet": _snippet(r.get("matn_original") or "", 95),
                    }
                )
            continue

        # 2) No graded peer -> apply Chain-vs-Matn Safety Guard against dropped records
        if len(ut) < MIN_SEMANTIC_TOKENS:
            continue
        cand_d = set(d_by_hash.get(uhash, ()))
        cand_d.update(_query_3gram_candidates(ut, d_inverted, min_hits=2))
        mawdu_match: tuple[float, int] | None = None
        chain_match: tuple[float, int] | None = None

        for di in cand_d:
            if d_cls[di] != ucls:
                continue
            if len(d_toks[di]) < MIN_SEMANTIC_TOKENS:
                continue
            exact = bool(uhash and uhash == dropped[di].get("matn_hash"))
            sim, lr, _, sh = fast_pair_metrics(ut, us, usort, d_toks[di], d_sets[di], d_sorted[di])
            if not (exact or (sim >= STRICT_SIM_THRESHOLD and lr >= STRICT_LEN_RATIO and sh >= STRICT_MIN_SHARED)):
                continue
            _, is_mawdu = d_verdict_scope[di]
            if is_mawdu and sahabi_compatible(
                r.get("sahabi_name") or "", dropped[di].get("sahabi_name") or "", allow_unknown=False
            ):
                if mawdu_match is None or sim > mawdu_match[0]:
                    mawdu_match = (sim, di)
            else:
                if chain_match is None or sim > chain_match[0]:
                    chain_match = (sim, di)

        if mawdu_match is not None:
            di = mawdu_match[1]
            dr = dropped[di]
            quarantined_from_unknown_idxs.add(ui)
            reason = f"inherited_mawdu_matn:{dr['book_id']}#{dr.get('hadith_num')}"
            note = (
                f"عُزل بحاجز الوضع الصريح على المتن لمطابقته {_format_cite(dr)}: "
                f"{_snippet(dr.get('grade_note_ar') or dr.get('drop_reason') or 'موضوع', 95)}"
            )
            extra_quarantine_rows.append(
                _to_dropped_row(r, drop_reason=reason, grade_note_ar=note, rescued_by_matn_hash=None)
            )
            samples["inherited_mawdu"].append(
                {
                    "unknown_cite": _format_cite(r),
                    "mawdu_cite": _format_cite(dr),
                    "mawdu_note": _snippet(dr.get("grade_note_ar") or dr.get("drop_reason") or "", 80),
                    "sim": round(mawdu_match[0], 3),
                    "snippet": _snippet(r.get("matn_original") or "", 95),
                }
            )
        elif chain_match is not None:
            di = chain_match[1]
            dr = dropped[di]
            chain_weak_warnings_count += 1
            sep = " | " if (r.get("grade_note_ar") or "").strip() else ""
            r["grade_note_ar"] = (
                f"{r.get('grade_note_ar', '')}{sep}تنبيه: ورد متنه بإسناد ضعيف في {_format_cite(dr)} — "
                f"يُتحقق من إسناد هذه الرواية عبر الدرر"
            )
            r["b2_grading_source"] = "unknown_chain_weak_warning"
            if len(samples["chain_weak_warnings"]) < 6:
                samples["chain_weak_warnings"].append(
                    {
                        "unknown_cite": _format_cite(r),
                        "drop_cite": _format_cite(dr),
                        "drop_reason": dr.get("drop_reason") or "",
                        "sim": round(chain_match[0], 3),
                        "snippet": _snippet(r.get("matn_original") or "", 95),
                    }
                )

    # --- B2.3: Quarantine Matn Rescue across all 15,881 original dropped rows ---
    # Build lookup over final authentic (sahih/hasan) kept rows (excluding newly quarantined unknowns)
    auth_by_hash: dict[str, list[int]] = defaultdict(list)
    auth_short_by_hash: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(kept):
        if i in quarantined_from_unknown_idxs:
            continue
        if r["grade_tier"] in ("sahih", "hasan") and r.get("matn_hash"):
            if len(k_toks[i]) >= MIN_SEMANTIC_TOKENS:
                auth_by_hash[r["matn_hash"]].append(i)
            else:
                auth_short_by_hash[r["matn_hash"]].append(i)

    quarantine_rescued_general = 0
    for di, dr in enumerate(dropped):
        if dropped_rescued_hash[di] is not None:
            continue  # Already rescued via Majma' mukhtalaf in B2.2
        dt, ds, dsort, dcls = d_toks[di], d_sets[di], d_sorted[di], d_cls[di]
        dhash = dr.get("matn_hash") or ""
        best_auth_target: tuple[tuple[int, int, int, float], int] | None = None

        if len(dt) < MIN_SEMANTIC_TOKENS:
            for ki in auth_short_by_hash.get(dhash, ()):
                kr = kept[ki]
                if kr["narration_type"] != dr.get("narration_type"):
                    continue
                if not sahabi_compatible(
                    dr.get("sahabi_name") or "", kr.get("sahabi_name") or "", allow_unknown=False
                ):
                    continue
                key = (
                    1 if is_sahihayn_immune(kr) else 0,
                    GRADE_SCORE.get(kr["grade_tier"], 0),
                    int(kr["authority_weight"]),
                    1.0,
                )
                if best_auth_target is None or key > best_auth_target[0]:
                    best_auth_target = (key, ki)
        else:
            cand_k: set[int] = set(auth_by_hash.get(dhash, ()))
            cand_k.update(_query_3gram_candidates(dt, k_inverted, min_hits=2))
            for ki in cand_k:
                if ki in quarantined_from_unknown_idxs:
                    continue
                kr = kept[ki]
                if kr["grade_tier"] not in ("sahih", "hasan"):
                    continue
                if k_cls[ki] != dcls:
                    continue
                if len(k_toks[ki]) < MIN_SEMANTIC_TOKENS:
                    continue
                exact = bool(dhash and dhash == kr.get("matn_hash"))
                sim, lr, cont, sh = fast_pair_metrics(dt, ds, dsort, k_toks[ki], k_sets[ki], k_sorted[ki])
                if not exact:
                    ok_sim = sim >= RESCUE_SIM_THRESHOLD and lr >= RESCUE_LEN_RATIO and sh >= RESCUE_MIN_SHARED
                    ok_cont = (
                        cont >= 0.90
                        and len(dt) >= 5
                        and len(dt) <= len(k_toks[ki]) * 1.15
                        and sh >= 5
                    )
                    if not (ok_sim or ok_cont):
                        continue
                key = (
                    1 if is_sahihayn_immune(kr) else 0,
                    GRADE_SCORE.get(kr["grade_tier"], 0),
                    int(kr["authority_weight"]),
                    sim,
                )
                if best_auth_target is None or key > best_auth_target[0]:
                    best_auth_target = (key, ki)

        if best_auth_target is not None:
            ki = best_auth_target[1]
            kr = kept[ki]
            dropped_rescued_hash[di] = kr.get("matn_hash") or None
            dropped_rescue_note[di] = f"متنه محفوظ بطريق {GRADE_AR_LABEL[kr['grade_tier']]} في {_format_cite(kr)}"
            quarantine_rescued_general += 1
            seen_b = Counter(s["drop_book_id"] for s in samples["quarantine_rescued"])
            if seen_b[int(dr["book_id"])] < 2 and len(samples["quarantine_rescued"]) < 12:
                samples["quarantine_rescued"].append(
                    {
                        "drop_book_id": int(dr["book_id"]),
                        "drop_cite": _format_cite(dr),
                        "drop_reason": dr.get("drop_reason") or "",
                        "kept_cite": _format_cite(kr),
                        "kept_grade": kr["grade_tier"],
                        "sim": round(best_auth_target[0][3], 3),
                        "snippet": _snippet(dr.get("matn_original") or "", 95),
                    }
                )

    # --- Finalize graded & quarantine lists + strict post-condition checks ---
    final_graded: list[dict[str, Any]] = []
    for i, r in enumerate(kept):
        if i in quarantined_from_unknown_idxs:
            continue
        # Enforce Sahihayn Immunity & Mukhtalaf invariants on EVERY output record
        if is_sahihayn_immune(r):
            r["grade_tier"] = "sahih"
            r["grade_weakened_list"] = []
        elif r["grade_tier"] == "mukhtalaf":
            normalize_mukhtalaf_record(r)
        else:
            r["grade_weakened_list"] = []
        r.setdefault("b2_grading_source", "")
        final_graded.append(r)

    final_quarantine: list[DroppedHadithRow] = []
    unrescued_book_seen: Counter[int] = Counter()
    for di, dr in enumerate(dropped):
        note = dr.get("grade_note_ar") or ""
        if dropped_rescue_note[di]:
            sep = " | " if note.strip() else ""
            note = f"{note}{sep}{dropped_rescue_note[di]}"
        qrow = _to_dropped_row(
            dr,
            grade_note_ar=note,
            rescued_by_matn_hash=dropped_rescued_hash[di],
        )
        final_quarantine.append(qrow)
        if qrow.rescued_by_matn_hash is None and len(samples["quarantine_unrescued"]) < 10:
            if unrescued_book_seen[qrow.book_id] < 2:
                unrescued_book_seen[qrow.book_id] += 1
                samples["quarantine_unrescued"].append(
                    {
                        "book_id": qrow.book_id,
                        "cite": _format_cite(dr),
                        "drop_reason": qrow.drop_reason,
                        "note": _snippet(qrow.grade_note_ar, 85),
                        "snippet": _snippet(qrow.matn_original, 95),
                    }
                )
    final_quarantine.extend(extra_quarantine_rows)

    # Hard Invariant Assertions (Gates 3 & 4)
    sahihayn_violations = sum(
        1
        for r in final_graded
        if int(r["book_id"]) in (1681, 1727)
        and r["narration_type"] in ("marfu", "qudsi")
        and r["grade_tier"] != "sahih"
    )
    bad_mukhtalaf = sum(
        1
        for r in final_graded
        if r["grade_tier"] == "mukhtalaf"
        and (
            not (r.get("grade_authenticated_by") or "").strip()
            or not (1 <= len(r.get("grade_weakened_list") or []) <= MAX_WEAKENERS)
        )
    )
    daif_in_graded = sum(1 for r in final_graded if r["grade_tier"] == "daif_consensus")

    # Per-book final metrics
    per_book_out: list[dict[str, Any]] = []
    out_by_book: dict[int, list[dict[str, Any]]] = defaultdict(list)
    q_by_book: dict[int, list[DroppedHadithRow]] = defaultdict(list)
    for r in final_graded:
        out_by_book[int(r["book_id"])].append(r)
    for q in final_quarantine:
        q_by_book[q.book_id].append(q)

    for bid in sorted(init_by_book.keys(), key=lambda x: (init_by_book[x]["tier"], x)):
        st = init_by_book[bid]
        rows_b = out_by_book.get(bid, [])
        q_b = q_by_book.get(bid, [])
        g_cnt = Counter(r["grade_tier"] for r in rows_b)
        cw_cnt = sum(1 for r in rows_b if r.get("b2_grading_source") == "unknown_chain_weak_warning")
        q_resc = sum(1 for q in q_b if q.rescued_by_matn_hash is not None)
        per_book_out.append(
            {
                **st,
                "kept_out": len(rows_b),
                "drop_out": len(q_b),
                "sahih": g_cnt["sahih"],
                "hasan": g_cnt["hasan"],
                "mukhtalaf": g_cnt["mukhtalaf"],
                "unk_out": g_cnt["unknown"],
                "inherited": inherited_by_book.get(bid, 0),
                "chain_weak_warn": cw_cnt,
                "q_rescued": q_resc,
            }
        )

    elapsed = time.perf_counter() - t0
    stats = {
        "elapsed_sec": round(elapsed, 2),
        "rapidfuzz": HAS_RAPIDFUZZ,
        "kept_in": n_kept,
        "kept_out": len(final_graded),
        "drop_in": n_drop,
        "quarantine_out": len(final_quarantine),
        "majma_ao_total": majma_ao_total,
        "majma_ao_fold": majma_ao_fold,
        "majma_ao_rescue": majma_ao_rescue,
        "majma_ao_unmatched": majma_ao_unmatched,
        "sahihayn_immune_applied": sahihayn_immune_applied,
        "reconciled_mukhtalaf": reconciled_mukhtalaf_count,
        "inherited_total": inherited_total,
        "chain_weak_warnings": chain_weak_warnings_count,
        "inherited_mawdu_quarantined": len(extra_quarantine_rows),
        "quarantine_rescued_general": quarantine_rescued_general,
        "quarantine_rescued_total": sum(1 for q in final_quarantine if q.rescued_by_matn_hash is not None),
        "sahihayn_violations": sahihayn_violations,
        "bad_mukhtalaf": bad_mukhtalaf,
        "daif_in_graded": daif_in_graded,
        "grade_counts": dict(Counter(r["grade_tier"] for r in final_graded)),
        "per_book": per_book_out,
    }
    return B2Result(graded=final_graded, quarantine=final_quarantine, stats=stats, samples=samples)


def _atomic_write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _write_b2_report(res: B2Result, path: Path = B2_REPORT_PATH) -> None:
    st = res.stats
    smp = res.samples
    nasai_row = next((b for b in st["per_book"] if b["book_id"] == 829), None)
    nasai_unk_in = nasai_row["unk_in"] if nasai_row else 0
    nasai_unk_out = nasai_row["unk_out"] if nasai_row else 0
    nasai_pct = (nasai_unk_in - nasai_unk_out) * 100.0 / max(1, nasai_unk_in)

    g1 = nasai_unk_out <= 2500 and nasai_pct >= 53.0
    g2 = (820 <= st["majma_ao_fold"] <= 960) and (240 <= st["majma_ao_rescue"] <= 330) and (
        st["majma_ao_fold"] + st["majma_ao_rescue"] + st["majma_ao_unmatched"] == st["majma_ao_total"]
    )
    g3 = st["sahihayn_violations"] == 0
    g4 = st["bad_mukhtalaf"] == 0 and st["daif_in_graded"] == 0
    all_pass = g1 and g2 and g3 and g4

    lines: list[str] = []
    w = lines.append
    w("# تقرير تدقيق محرك الأحكام والتوريث والإنقاذ (`Stage B2 — Global Grading Audit`)")
    w("")
    w(
        f"> **الحالة الآلية:** **{'✅ PASS — READY FOR AUDIT' if all_pass else '❌ NEEDS REVIEW'}** | "
        f"**المدخلات:** `{st['kept_in']:,}` مقبول + `{st['drop_in']:,}` محجور | "
        f"**المخرجات:** `{st['kept_out']:,}` في `b2_graded.jsonl` + `{st['quarantine_out']:,}` في `b2_quarantine.jsonl` | "
        f"**الزمن:** `{st['elapsed_sec']:.2f}s` (`rapidfuzz={st['rapidfuzz']}`)"
    )
    w("")
    w("---")
    w("")
    w("## 1. التحقق الآلي من بوابات اعتماد `B2`")
    w("")
    w("| البوابة | المعيار | النتيجة الفعلية | الحالة |")
    w("| --- | --- | --- | :-: |")
    w(
        f"| **بوابة 1: توريث `unknown` (النسائي `829`)** | `<= 2,500` (`>= 53%`) | "
        f"`{nasai_unk_in:,} ← {nasai_unk_out:,}` (`{nasai_pct:.1f}%` مورَّث) | {'✅' if g1 else '❌'} |"
    )
    w(
        f"| **بوابة 2: إنقاذ `is_ahmad_only` (قرار #5)** | طيّ `~850-950` + إنقاذ `~240-320` + `0` ضياع | "
        f"طيّ `{st['majma_ao_fold']:,}` + إنقاذ `{st['majma_ao_rescue']:,}` + محفوظ `{st['majma_ao_unmatched']:,}` = `{st['majma_ao_total']:,}` | {'✅' if g2 else '❌'} |"
    )
    w(
        f"| **بوابة 3: حصانة الصحيحين (قرار #3)** | `0` مرفوع/قدسي في `1681/1727` غير `sahih` | "
        f"`{st['sahihayn_violations']}` مخالفة (حماية `{st['sahihayn_immune_applied']}` نظيراً) | {'✅' if g3 else '❌'} |"
    )
    w(
        f"| **بوابة 4: ضابط `mukhtalaf` وخلوّ الضعيف** | `0` بدون مصحّح أو `>3` مضعّفين، `0` `daif_consensus` | "
        f"`bad_mukhtalaf={st['bad_mukhtalaf']}`، `daif_in_graded={st['daif_in_graded']}` | {'✅' if g4 else '❌'} |"
    )
    w("")
    w(
        f"- **توزيع الدرجات النهائي في `b2_graded.jsonl` (`{st['kept_out']:,}`):** "
        f"`sahih={st['grade_counts'].get('sahih', 0):,}` | "
        f"`hasan={st['grade_counts'].get('hasan', 0):,}` | "
        f"`mukhtalaf={st['grade_counts'].get('mukhtalaf', 0):,}` | "
        f"`unknown={st['grade_counts'].get('unknown', 0):,}`"
    )
    w(
        f"- **توريث `unknown` الإجمالي:** `{st['inherited_total']:,}` | "
        f"**تنبيهات تضعيف إسناد (محفوظة كـ `unknown`):** `{st['chain_weak_warnings']:,}` | "
        f"**عزل بحاجز الوضع الصريح (`inherited_mawdu_matn`):** `{st['inherited_mawdu_quarantined']:,}`"
    )
    w(
        f"- **إنقاذ متون الحجر الصحي (`rescued_by_matn_hash`):** `{st['quarantine_rescued_total']:,}` "
        f"(منها `{st['majma_ao_rescue']:,}` من `is_ahmad_only` + `{st['quarantine_rescued_general']:,}` مطابقة لمتون صحيحة/حسنة)"
    )
    w(
        f"- **مصالحة `mukhtalaf` عبر الكتب (ضابط تضعيف الحديث/المتن المعتمد):** `{st['reconciled_mukhtalaf']:,}` سجلاً."
    )
    w("")
    w("---")
    w("")
    w("## 2. جدول توزيع الأحكام قبل وبعد `B2` لكل كتاب (`14` كتاباً)")
    w("")
    w("| الكتاب | `id` | `T` | مقبول بعد | محجور بعد | `sahih` | `hasan` | `mukh` | `unk` قبل←بعد | مورَّث | تنبيه سندي | محجور مُنقَذ |")
    w("| --- | ---: | :-: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for b in st["per_book"]:
        w(
            f"| {b['book_name']} | `{b['book_id']}` | {b['tier']} | {b['kept_out']:,} | {b['drop_out']:,} | "
            f"{b['sahih']:,} | {b['hasan']:,} | {b['mukhtalaf']:,} | {b['unk_in']:,}←{b['unk_out']:,} | "
            f"{b['inherited']:,} | {b['chain_weak_warn']:,} | {b['q_rescued']:,} |"
        )
    w("")
    w("---")
    w("")
    w("## 3. عينات التدقيق الجنائي (`40+` عينة للمراجعة البصرية)")
    w("")
    w(f"### أ. عينات توريث `unknown` (`{min(10, len(smp['inherited']))}` عينات)")
    for s in smp["inherited"][:10]:
        w(
            f"- **[{s['unknown_cite']}]** ← ورث `{s['grade']}` من **[{s['peer_cite']}]** (`sim={s['sim']}`): "
            f"`{s['snippet']}`"
        )
    w("")
    w(f"### ب. عينات إنقاذ `is_ahmad_only` من `ahmad_dropped` إلى `mukhtalaf` (`{min(10, len(smp['majma_rescue']))}` عينات — قرار #5)")
    for s in smp["majma_rescue"][:10]:
        w(
            f"- **[{s['majma_cite']}]** ↔ **[{s['ahmad_cite']}]** (`sim={s['sim']}`) | "
            f"مصحّح: `{s['auth']}` | مضعّف: `{s['weak']}` | `{s['snippet']}`"
        )
    w("")
    w(f"### ج. عينات إنقاذ متون الحجر الصحي (`{min(10, len(smp['quarantine_rescued']))}` عينات)")
    for s in smp["quarantine_rescued"][:10]:
        w(
            f"- محجور **[{s['drop_cite']}]** (`{s['drop_reason']}`) ← متنه محفوظ عبر **[{s['kept_cite']}]** "
            f"(`{s['kept_grade']}`, `sim={s['sim']}`): `{s['snippet']}`"
        )
    w("")
    w(f"### د. عينات باقية في `b2_quarantine.jsonl` بلا نظير صحيح (`{min(10, len(smp['quarantine_unrescued']))}` عينات — التحقق من صفر حذف خاطئ)")
    for s in smp["quarantine_unrescued"][:10]:
        w(
            f"- **[{s['cite']}]** (`{s['drop_reason']}` | `{s['note']}`): `{s['snippet']}`"
        )
    w("")
    w(f"### هـ. جميع حالات العزل بحاجز الوضع الصريح (`inherited_mawdu_matn`: `{len(smp['inherited_mawdu'])}` حالة)")
    if smp["inherited_mawdu"]:
        for s in smp["inherited_mawdu"]:
            w(
                f"- **[{s['unknown_cite']}]** ↔ موضوع في **[{s['mawdu_cite']}]** (`sim={s['sim']}` | `{s['mawdu_note']}`): "
                f"`{s['snippet']}`"
            )
    else:
        w("- *(لا توجد حالات مطابقة بشروط الوضع الصريح وتوافق الصحابي)*")
    w("")
    w(f"### و. عينات حاجز الأمان السندي (`unknown_chain_weak_warning`: `{min(5, len(smp['chain_weak_warnings']))}` عينات من `{st['chain_weak_warnings']:,}`)")
    for s in smp["chain_weak_warnings"][:5]:
        w(
            f"- بقي `unknown` **[{s['unknown_cite']}]** (تنبيه فقط لمطابقة `{s['drop_cite']}`: `{s['drop_reason']}`, `sim={s['sim']}`): "
            f"`{s['snippet']}`"
        )
    w("")
    w(f"### ز. عينات مصالحة `mukhtalaf` عبر الكتب (`{min(10, len(smp['reconciled_mukhtalaf']))}` عينات من `{st['reconciled_mukhtalaf']:,}`)")
    if smp["reconciled_mukhtalaf"]:
        for s in smp["reconciled_mukhtalaf"][:10]:
            w(
                f"- **[{s['cite']}]** (`{s['old_grade']} ← mukhtalaf`) | مصحّح: `{s['auth']}` | مضعّف: `{s['weak']}` | `{s['snippet']}`"
            )
    else:
        w("- *(لا توجد تحولات `mukhtalaf` إضافية عبر الكتب خارج قرار #5)*")
    w("")
    w(f"### ح. عينات حصانة الصحيحين (`{min(5, len(smp['sahihayn_immunity']))}` عينات من `{st['sahihayn_immune_applied']:,}`)")
    for s in smp["sahihayn_immunity"][:5]:
        w(
            f"- **[{s['sahihayn_cite']}]** (`sahih` محصّن) حمى نظيره **[{s['other_cite']}]** (كان `{s['other_old_grade']}`): "
            f"`{s['snippet']}`"
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def run_b2_pipeline(
    *,
    staged_dir: Path = STAGED_DIR,
    graded_out: Path = B2_GRADED_PATH,
    quarantine_out: Path = B2_QUARANTINE_PATH,
    report_out: Path = B2_REPORT_PATH,
) -> B2Result:
    main_files = sorted(
        p for p in staged_dir.glob("*.jsonl") if not p.name.endswith("_dropped.jsonl")
    )
    if len(main_files) != 14:
        raise RuntimeError(f"Expected 14 staged book files in {staged_dir}, found {len(main_files)}")

    kept_in: list[dict[str, Any]] = []
    dropped_in: list[dict[str, Any]] = []
    for mf in main_files:
        with mf.open(encoding="utf-8") as f:
            for ln in f:
                if ln.strip():
                    kept_in.append(json.loads(ln))
        df = staged_dir / mf.name.replace(".jsonl", "_dropped.jsonl")
        if df.exists():
            with df.open(encoding="utf-8") as f:
                for ln in f:
                    if ln.strip():
                        dropped_in.append(json.loads(ln))

    res = run_global_grading_on_records(kept_in, dropped_in)
    _atomic_write_jsonl(graded_out, res.graded)
    _atomic_write_jsonl(quarantine_out, [q.to_dict() for q in res.quarantine])
    _write_b2_report(res, report_out)
    return res


def main() -> int:
    res = run_b2_pipeline()
    st = res.stats
    nasai = next((b for b in st["per_book"] if b["book_id"] == 829), {})
    print(
        f"=== B2 GLOBAL GRADING COMPLETE ({st['elapsed_sec']:.2f}s, rapidfuzz={st['rapidfuzz']}) ===\n"
        f"In: kept={st['kept_in']:,}, dropped={st['drop_in']:,} -> Out: graded={st['kept_out']:,}, quarantine={st['quarantine_out']:,}\n"
        f"Grades: {st['grade_counts']}\n"
        f"Nasai (829) unknown: {nasai.get('unk_in', 0):,} -> {nasai.get('unk_out', 0):,} (inherited={nasai.get('inherited', 0):,})\n"
        f"Majma is_ahmad_only ({st['majma_ao_total']:,}): fold={st['majma_ao_fold']:,}, rescue_mukhtalaf={st['majma_ao_rescue']:,}, unmatched={st['majma_ao_unmatched']:,}\n"
        f"Unknown: inherited={st['inherited_total']:,}, chain_weak_warn={st['chain_weak_warnings']:,}, mawdu_quarantined={st['inherited_mawdu_quarantined']:,}\n"
        f"Quarantine rescued total={st['quarantine_rescued_total']:,} (general={st['quarantine_rescued_general']:,})\n"
        f"Reconciled mukhtalaf={st['reconciled_mukhtalaf']:,} | Sahihayn immune applied={st['sahihayn_immune_applied']:,}\n"
        f"Violations: sahihayn={st['sahihayn_violations']}, bad_mukhtalaf={st['bad_mukhtalaf']}, daif_in_graded={st['daif_in_graded']}\n"
        f"Outputs: {B2_GRADED_PATH} | {B2_QUARANTINE_PATH}\n"
        f"Report:  {B2_REPORT_PATH}"
    )
    if st["sahihayn_violations"] or st["bad_mukhtalaf"] or st["daif_in_graded"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
