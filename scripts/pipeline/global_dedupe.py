from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import time
from typing import Any

from scripts.pipeline.common_arabic import format_mukhtalaf_weakeners, normalize_ar
from scripts.pipeline.common_models import (
    BOOK_REPORTS_DIR,
    FinalHadithRow,
    STAGE_B_DIR,
)
from scripts.pipeline.global_grading import (
    B2_GRADED_PATH,
    GLOBAL_SHINGLE_MAX_DF,
    GRADE_AR_LABEL,
    HAS_RAPIDFUZZ,
    MAX_WEAKENERS,
    MIN_SEMANTIC_TOKENS,
    _build_3gram_index,
    _extract_candidate_pairs_from_inverted,
    _format_cite,
    _snippet,
    fast_pair_metrics,
    is_sahihayn_immune,
    narration_class,
    rank_and_cap_weakeners,
    sahabi_compatible,
)
from scripts.pipeline.local_dedupe import GRADE_SCORE, TYPE_SCORE, _UnionFind, content_tokens
from scripts.pipeline.resolve_kinship_sahabi import is_bare_kinship

# Stage B3 thresholds (07_stage_b_breakdown_plan.md & 09_stage_b_prompts.md)
STRICT_MERGE_SIM = 0.88
STRICT_MERGE_LEN = 0.80
STRICT_MERGE_MIN_SHARED = 4

DRIFT_GUARD_SIM = 0.84
DRIFT_GUARD_LEN = 0.78

SUBSET_CONTAINMENT = 0.90
SUBSET_MAX_LEN_RATIO = 0.80
SUBSET_MIN_SHORT_TOKENS = 5
SUBSET_DIFF_SAHABI_MIN_SHARED = 8
SUBSET_DIFF_SAHABI_MAX_UNIQ = 1
SUBSET_DIRECT_CHAIN_CONTAINMENT = 0.88

CLUSTER_SIM_MIN = 0.55
CLUSTER_CONTAINMENT_MIN = 0.82
CLUSTER_MIN_SHARED = 4
CLUSTER_CROSS_CLASS_SIM = 0.72
CLUSTER_CROSS_CLASS_CONT = 0.85
MAX_CLUSTER_SIZE = 25

RESIDUAL_MARKUP_RE = re.compile(r"<(?:a|span|hadeeth|s\d+|hr|p|div)\b|&quot;|⦗|⦘", re.IGNORECASE)

B3_FINAL_ROWS_PATH = STAGE_B_DIR / "b3_final_rows.jsonl"
B3_REPORT_PATH = BOOK_REPORTS_DIR / "15c_stage_b_dedupe_report.md"


def global_representative_score(rec: dict[str, Any]) -> tuple[int, int, int]:
    """Deterministic representative ranking: Sahihayn > Tier 1 > soundest grade > marfu > fuller Matn > explicit Sahabi."""
    sah = (rec.get("sahabi_name") or "").strip()
    sahabi_bonus = 40 if (sah and not is_bare_kinship(sah)) else 0
    score = (
        int(rec.get("authority_weight") or 0) * 10
        + GRADE_SCORE.get(rec.get("grade_tier") or "unknown", 0)
        + TYPE_SCORE.get(rec.get("narration_type") or "marfu", 0)
        + min(int(rec.get("matn_word_count") or 0), 220) * 2
        + sahabi_bonus
    )
    hni = rec.get("hadith_num_int")
    hni_tie = -(int(hni)) if hni is not None else -9999999
    return (score, -int(rec.get("tier") or 9), hni_tie)


def _citation_sort_key(cit: dict[str, Any]) -> tuple[int, int, int, int, str]:
    hnum = str(cit.get("hadith_num") or "")
    m = re.match(r"^(\d+)", hnum)
    hni = int(m.group(1)) if m else 9999999
    return (
        int(cit.get("_tier", 9)),
        -int(cit.get("_weight", 0)),
        int(cit.get("book_id") or 0),
        hni,
        hnum,
    )


def _citation_dedup_key(cit: dict[str, Any]) -> tuple[Any, ...]:
    hnum = cit.get("hadith_num")
    if hnum is not None and str(hnum).strip():
        return (int(cit.get("book_id") or 0), str(hnum).strip())
    # For unnumbered items (e.g. Bukhari mu'allaqat / Malik athar), distinguish by vol, page, and snippet tag
    return (
        int(cit.get("book_id") or 0),
        None,
        str(cit.get("vol") or ""),
        cit.get("page_num"),
        cit.get("_unnum_tag", ""),
    )


def _make_citation_dict(
    rec: dict[str, Any],
    *,
    relation: str,
    include_sahabi: bool = False,
) -> dict[str, Any]:
    cit: dict[str, Any] = {
        "book_name": rec.get("book_name") or "",
        "book_id": int(rec["book_id"]),
        "vol": rec.get("vol"),
        "page_num": rec.get("page_num"),
        "hadith_num": rec.get("hadith_num"),
        "grade_short": GRADE_AR_LABEL.get(rec.get("grade_tier") or "unknown", rec.get("grade_tier") or ""),
        "relation": relation,
        "narration_type": rec.get("narration_type") or "marfu",
        "_tier": int(rec.get("tier") or 9),
        "_weight": int(rec.get("authority_weight") or 0),
    }
    if not (rec.get("hadith_num") or "").strip() if isinstance(rec.get("hadith_num"), str) else rec.get("hadith_num") is None:
        cit["_unnum_tag"] = (rec.get("matn_hash") or "")[:10]
    if include_sahabi and (rec.get("sahabi_name") or "").strip():
        cit["sahabi_name"] = rec["sahabi_name"]
    return cit


def _convert_internal_takhrij(parent_rec: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    bid = int(parent_rec["book_id"])
    bname = parent_rec.get("book_name") or ""
    tier = int(parent_rec.get("tier") or 9)
    weight = int(parent_rec.get("authority_weight") or 0)
    parent_nt = parent_rec.get("narration_type") or "marfu"
    for idx, tk in enumerate(parent_rec.get("internal_takhrij") or []):
        hnum = tk.get("hadith_num")
        g_raw = tk.get("grade_tier") or parent_rec.get("grade_tier") or "unknown"
        raw_nt = tk.get("narration_type") or parent_nt
        is_mut_ptr = raw_nt == "mutabaah_pointer"
        cit: dict[str, Any] = {
            "book_name": bname,
            "book_id": bid,
            "vol": tk.get("vol"),
            "page_num": tk.get("page_num"),
            "hadith_num": hnum,
            "grade_short": GRADE_AR_LABEL.get(g_raw, str(g_raw)),
            "relation": "متابعة/إحالة في نفس الكتاب" if is_mut_ptr else "موضع آخر في نفس الكتاب",
            "narration_type": parent_nt if is_mut_ptr else raw_nt,
            "_from_stage_a_internal": True,
            "_tier": tier,
            "_weight": weight,
        }
        if hnum is None or not str(hnum).strip():
            cit["_unnum_tag"] = f"{(parent_rec.get('matn_hash') or '')[:8]}_{idx}"
        out.append(cit)
    return out


def _strip_internal_citation_keys(citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return clean sorted public citation dicts without private helper keys."""
    ordered = sorted(citations, key=_citation_sort_key)
    cleaned: list[dict[str, Any]] = []
    for c in ordered:
        pub: dict[str, Any] = {
            "book_name": c["book_name"],
            "book_id": c["book_id"],
            "vol": c["vol"],
            "page_num": c["page_num"],
            "hadith_num": c["hadith_num"],
            "grade_short": c["grade_short"],
            "relation": c["relation"],
        }
        if c.get("sahabi_name"):
            pub["sahabi_name"] = c["sahabi_name"]
        cleaned.append(pub)
    return cleaned


@dataclass(slots=True)
class B3Result:
    rows: list[FinalHadithRow]
    stats: dict[str, Any]
    samples: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    golden: dict[str, Any] = field(default_factory=dict)


def run_global_dedupe_on_records(b2_records: list[dict[str, Any]]) -> B3Result:
    """Pure in-memory Stage B3 engine (Strict Merge + Drift Guard + Safe Subset + Global Clustering)."""
    t0 = time.perf_counter()
    n = len(b2_records)
    if n == 0:
        return B3Result(rows=[], stats={"input_count": 0, "output_count": 0})

    # Precompute per-book input inventory & Zero Citation Loss baseline
    book_meta: dict[int, dict[str, Any]] = {}
    input_unique_cit_keys: set[tuple[Any, ...]] = set()
    total_input_citations = 0

    for r in b2_records:
        bid = int(r["book_id"])
        bm = book_meta.setdefault(
            bid,
            {
                "book_id": bid,
                "book_name": r.get("book_name") or str(bid),
                "tier": int(r.get("tier") or 1),
                "authority_weight": int(r.get("authority_weight") or 0),
                "input_rows": 0,
                "input_internal_takhrij": 0,
            },
        )
        bm["input_rows"] += 1
        itk = r.get("internal_takhrij") or []
        bm["input_internal_takhrij"] += len(itk)
        total_input_citations += 1 + len(itk)
        input_unique_cit_keys.add(_citation_dedup_key(_make_citation_dict(r, relation="أصل")))
        for c in _convert_internal_takhrij(r):
            input_unique_cit_keys.add(_citation_dedup_key(c))

    # Precompute normalized token structures
    toks = [content_tokens(r.get("matn_clean") or "") for r in b2_records]
    sets = [frozenset(tl) for tl in toks]
    sorted_strs = [" ".join(sorted(tl)) for tl in toks]
    ncls = [narration_class(r.get("narration_type") or "marfu") for r in b2_records]

    # Map Ahmad (25794) records for explicit B2 majma_ahmad_fold links
    ahmad_lookup: dict[str, int] = {}
    for i, r in enumerate(b2_records):
        if int(r["book_id"]) == 25794 and r.get("hadith_num"):
            ahmad_lookup[str(r["hadith_num"])] = i

    # Audit buckets
    samples: dict[str, list[dict[str, Any]]] = {
        "strict_merge": [],
        "subset_fold": [],
        "rejected_pairs": [],
        "clusters_ziyadat": [],
        "clusters_marfu_mawquf": [],
    }
    rejected_reason_seen: Counter[str] = Counter()

    def _record_rejected(reason: str, ra: dict[str, Any], rb: dict[str, Any], sim: float, lr: float, cont: float) -> None:
        if len(samples["rejected_pairs"]) >= 12 or rejected_reason_seen[reason] >= 3:
            return
        rejected_reason_seen[reason] += 1
        samples["rejected_pairs"].append(
            {
                "reason": reason,
                "a_cite": _format_cite(ra),
                "b_cite": _format_cite(rb),
                "a_type": ra.get("narration_type"),
                "b_type": rb.get("narration_type"),
                "sim": round(sim, 3),
                "lr": round(lr, 3),
                "cont": round(cont, 3),
                "a_snip": _snippet(ra.get("matn_original") or "", 75),
                "b_snip": _snippet(rb.get("matn_original") or "", 75),
            }
        )

    # =========================================================================
    # B3.1 — Strict Merge + Explicit Majma->Ahmad Fold + Transitive Drift Guard
    # =========================================================================
    uf = _UnionFind(n)
    explicit_fold_pairs: set[tuple[int, int]] = set()
    forced_cluster_record_pairs: list[tuple[int, int]] = []
    exact_merges = 0
    near_merges = 0
    majma_explicit_folds = 0
    short_exact_merges = 0

    # 1) Explicit B2 majma_ahmad_fold links (strictly respecting Decision #4 narration_class!)
    for i, r in enumerate(b2_records):
        ft = r.get("b2_fold_into_target")
        if not ft:
            continue
        ai = ahmad_lookup.get(str(ft.get("hadith_num") or ""))
        if ai is None or ai == i:
            continue
        if ncls[i] != ncls[ai]:
            # Decision #4: NEVER merge prophetic with mawquf/maqtu! Link via cluster_id instead.
            forced_cluster_record_pairs.append((i, ai))
            continue
        uf.union(i, ai)
        explicit_fold_pairs.add((i, ai))
        explicit_fold_pairs.add((ai, i))
        majma_explicit_folds += 1

    # 2) Exact matn_hash merge (respecting Decision #4 + Short-Matn Guard < 4 semantic tokens)
    by_hash_ge4: dict[str, list[int]] = defaultdict(list)
    by_hash_lt4: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(b2_records):
        h = r.get("matn_hash") or ""
        if not h:
            continue
        if len(toks[i]) >= MIN_SEMANTIC_TOKENS:
            by_hash_ge4[h].append(i)
        else:
            by_hash_lt4[h].append(i)

    for idxs in by_hash_ge4.values():
        if len(idxs) < 2:
            continue
        by_c: dict[str, list[int]] = defaultdict(list)
        for i in idxs:
            by_c[ncls[i]].append(i)
        # If multiple narration classes share the exact same hash, record Decision #4 conflict!
        if len(by_c) > 1:
            cls_keys = sorted(by_c.keys())
            for ci in range(len(cls_keys)):
                for cj in range(ci + 1, len(cls_keys)):
                    a0, b0 = by_c[cls_keys[ci]][0], by_c[cls_keys[cj]][0]
                    forced_cluster_record_pairs.append((a0, b0))
                    _record_rejected(
                        "حاجز الرفع والوقف (قرار #4)",
                        b2_records[a0],
                        b2_records[b0],
                        1.0,
                        1.0,
                        1.0,
                    )
        for g in by_c.values():
            if len(g) > 1:
                first = g[0]
                for other in g[1:]:
                    if uf.find(first) != uf.find(other):
                        uf.union(first, other)
                        exact_merges += 1

    # Short Matns (< 4 content tokens): exact hash + exact same narration_type + compatible Sahabi ONLY
    for idxs in by_hash_lt4.values():
        if len(idxs) < 2:
            continue
        for p in range(len(idxs) - 1):
            a = idxs[p]
            for q in range(p + 1, len(idxs)):
                b = idxs[q]
                if uf.find(a) == uf.find(b):
                    continue
                if b2_records[a]["narration_type"] != b2_records[b]["narration_type"]:
                    continue
                if not sahabi_compatible(
                    b2_records[a].get("sahabi_name") or "",
                    b2_records[b].get("sahabi_name") or "",
                    allow_unknown=False,
                ):
                    _record_rejected(
                        "متن قصير (<4 كلمات) بصحابي مختلف",
                        b2_records[a],
                        b2_records[b],
                        1.0,
                        1.0,
                        1.0,
                    )
                    continue
                uf.union(a, b)
                short_exact_merges += 1

    # 3) Near-exact strict merge via global 3-gram index
    inverted = _build_3gram_index(toks)
    cand_pairs = _extract_candidate_pairs_from_inverted(inverted, max_df=GLOBAL_SHINGLE_MAX_DF)

    for a, b in cand_pairs:
        if uf.find(a) == uf.find(b):
            continue
        la, lb = len(toks[a]), len(toks[b])
        if la < MIN_SEMANTIC_TOKENS or lb < MIN_SEMANTIC_TOKENS:
            continue
        if ncls[a] != ncls[b]:
            continue  # Decision #4 strictly enforced; cross-class handled in B3.3 clustering!
        len_ratio = (la / lb) if la <= lb else (lb / la)
        if len_ratio < STRICT_MERGE_LEN:
            continue
        sim, lr, cont, sh = fast_pair_metrics(
            toks[a], sets[a], sorted_strs[a], toks[b], sets[b], sorted_strs[b]
        )
        if sim >= STRICT_MERGE_SIM and lr >= STRICT_MERGE_LEN and sh >= STRICT_MERGE_MIN_SHARED:
            uf.union(a, b)
            near_merges += 1
        elif 0.78 <= sim < STRICT_MERGE_SIM and lr >= STRICT_MERGE_LEN and sh >= STRICT_MERGE_MIN_SHARED:
            if int(b2_records[a]["book_id"]) != int(b2_records[b]["book_id"]):
                _record_rejected(
                    "تشابه دون عتبة الدمج الصارم (0.88) -> يُربط بالعنقود",
                    b2_records[a],
                    b2_records[b],
                    sim,
                    lr,
                    cont,
                )

    # 4) Transitive Drift Guard (Hard Guardrail #3): directly validate every member against component rep!
    raw_comps: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        raw_comps[uf.find(i)].append(i)

    validated_groups: list[list[int]] = []
    drift_ejected_count = 0

    for comp in raw_comps.values():
        if len(comp) == 1:
            validated_groups.append(comp)
            continue

        remaining = list(comp)
        subgroups: list[list[int]] = []
        while remaining:
            remaining.sort(key=lambda idx: global_representative_score(b2_records[idx]), reverse=True)
            rep = remaining[0]
            kept_grp = [rep]
            ejected: list[int] = []
            for m in remaining[1:]:
                if (m, rep) in explicit_fold_pairs:
                    kept_grp.append(m)
                    continue
                if (
                    b2_records[m].get("matn_hash")
                    and b2_records[m].get("matn_hash") == b2_records[rep].get("matn_hash")
                ):
                    kept_grp.append(m)
                    continue
                sim, lr, cont, sh = fast_pair_metrics(
                    toks[rep], sets[rep], sorted_strs[rep], toks[m], sets[m], sorted_strs[m]
                )
                if sim >= DRIFT_GUARD_SIM and lr >= DRIFT_GUARD_LEN and sh >= STRICT_MERGE_MIN_SHARED:
                    kept_grp.append(m)
                else:
                    ejected.append(m)
                    drift_ejected_count += 1
                    _record_rejected(
                        "حاجز الانجراف المتعدي (Drift Guard < 0.84)",
                        b2_records[rep],
                        b2_records[m],
                        sim,
                        lr,
                        cont,
                    )
            subgroups.append(kept_grp)
            remaining = ejected

        validated_groups.extend(subgroups)
        # Link all split subgroups under shared cluster_id later in B3.3!
        if len(subgroups) > 1:
            anchor_rep = subgroups[0][0]
            for sg in subgroups[1:]:
                forced_cluster_record_pairs.append((anchor_rep, sg[0]))

    # Assemble post-Strict-Merge merged entries
    # Each entry carries: rep_dict, citations (with internal keys), member_orig_idxs, local_clusters
    merged_entries: list[dict[str, Any]] = []
    orig_idx_to_merged: dict[int, int] = {}
    strict_merge_sample_books: Counter[int] = Counter()

    for grp in validated_groups:
        grp.sort(key=lambda idx: global_representative_score(b2_records[idx]), reverse=True)
        rep_orig_idx = grp[0]
        rep = {
            **b2_records[rep_orig_idx],
            "grade_weakened_list": list(b2_records[rep_orig_idx].get("grade_weakened_list") or []),
        }
        rep_sah = (rep.get("sahabi_name") or "").strip()
        rep_needs_sah = not rep_sah or is_bare_kinship(rep_sah)

        # Start citations with rep's own internal_takhrij
        citations_map: dict[tuple[Any, ...], dict[str, Any]] = {}
        rep_primary_key = _citation_dedup_key(_make_citation_dict(rep, relation="أصل"))
        for c in _convert_internal_takhrij(rep):
            ck = _citation_dedup_key(c)
            if ck != rep_primary_key:
                citations_map.setdefault(ck, c)

        local_cl_keys: set[tuple[int, str]] = set()
        if rep.get("local_cluster_id"):
            local_cl_keys.add((int(rep["book_id"]), str(rep["local_cluster_id"])))

        any_sahihayn = is_sahihayn_immune(rep)
        extra_weakeners: list[str] = list(rep.get("grade_weakened_list") or [])
        m_idx = len(merged_entries)
        orig_idx_to_merged[rep_orig_idx] = m_idx

        for other_orig_idx in grp[1:]:
            orig_idx_to_merged[other_orig_idx] = m_idx
            other = b2_records[other_orig_idx]
            if other.get("local_cluster_id"):
                local_cl_keys.add((int(other["book_id"]), str(other["local_cluster_id"])))
            if is_sahihayn_immune(other):
                any_sahihayn = True

            # Sahabi promotion if winner lacks explicit Companion name
            other_sah = (other.get("sahabi_name") or "").strip()
            if rep_needs_sah and other_sah and not is_bare_kinship(other_sah):
                rep["sahabi_name"] = other_sah
                rep_sah = other_sah
                rep_needs_sah = False

            # Upgrade unknown rep if a folded peer was graded (safety net)
            if rep["grade_tier"] == "unknown" and other["grade_tier"] in ("sahih", "hasan", "mukhtalaf"):
                rep["grade_tier"] = other["grade_tier"]
                if other.get("grade_authenticated_by"):
                    rep["grade_authenticated_by"] = other["grade_authenticated_by"]
                if other["grade_tier"] == "mukhtalaf":
                    extra_weakeners.extend(other.get("grade_weakened_list") or [])
            elif rep["grade_tier"] == "mukhtalaf" and other["grade_tier"] == "mukhtalaf":
                extra_weakeners.extend(other.get("grade_weakened_list") or [])

            # Determine clean relation tag
            if (other_orig_idx, rep_orig_idx) in explicit_fold_pairs and int(rep["book_id"]) == 25794:
                rel = "تفرد أحمد في المجمع"
            elif other.get("narration_type") == "muallaq" and rep.get("narration_type") != "muallaq":
                rel = "معلق"
            else:
                rel = "مطابق"

            diff_sah = bool(
                other_sah
                and not is_bare_kinship(other_sah)
                and rep_sah
                and not sahabi_compatible(rep_sah, other_sah, allow_unknown=True)
            )
            ocit = _make_citation_dict(other, relation=rel, include_sahabi=diff_sah)
            ock = _citation_dedup_key(ocit)
            if ock != rep_primary_key:
                citations_map.setdefault(ock, ocit)
            for tkc in _convert_internal_takhrij(other):
                tck = _citation_dedup_key(tkc)
                if tck != rep_primary_key:
                    citations_map.setdefault(tck, tkc)

            # Collect 10 diverse Strict Merge audit samples (cross-book preferred)
            if (
                len(samples["strict_merge"]) < 10
                and int(other["book_id"]) != int(rep["book_id"])
                and strict_merge_sample_books[int(rep["book_id"])] < 2
            ):
                sim_s, lr_s, _, _ = fast_pair_metrics(
                    toks[rep_orig_idx],
                    sets[rep_orig_idx],
                    sorted_strs[rep_orig_idx],
                    toks[other_orig_idx],
                    sets[other_orig_idx],
                    sorted_strs[other_orig_idx],
                )
                strict_merge_sample_books[int(rep["book_id"])] += 1
                samples["strict_merge"].append(
                    {
                        "rep_cite": _format_cite(rep),
                        "other_cite": _format_cite(other),
                        "relation": rel,
                        "sim": round(sim_s, 3),
                        "lr": round(lr_s, 3),
                        "rep_sah": rep.get("sahabi_name") or "",
                        "other_sah": other.get("sahabi_name") or "",
                        "snippet": _snippet(rep.get("matn_original") or "", 95),
                    }
                )

        # Enforce Sahihayn Immunity & Mukhtalaf weakener cap after Strict Merge
        if any_sahihayn:
            rep["grade_tier"] = "sahih"
            rep["grade_weakened_list"] = []
        elif rep["grade_tier"] == "mukhtalaf":
            rep["grade_weakened_list"] = rank_and_cap_weakeners(extra_weakeners, max_items=MAX_WEAKENERS)
        else:
            rep["grade_weakened_list"] = []

        merged_entries.append(
            {
                "rep": rep,
                "rep_primary_key": rep_primary_key,
                "citations_map": citations_map,
                "local_cl_keys": local_cl_keys,
                "member_count": len(grp),
                "orig_rep_idx": rep_orig_idx,
            }
        )

    strict_folded_rows = n - len(merged_entries)

    # =========================================================================
    # B3.2 — Safe Subset-Superset Folding (Hard Guardrail #4 -> relation="مختصر")
    # =========================================================================
    m_len = len(merged_entries)
    m_toks = [content_tokens(e["rep"].get("matn_clean") or "") for e in merged_entries]
    m_sets = [frozenset(tl) for tl in m_toks]
    m_sorted = [" ".join(sorted(tl)) for tl in m_toks]
    m_ncls = [narration_class(e["rep"].get("narration_type") or "marfu") for e in merged_entries]
    m_scores = [global_representative_score(e["rep"]) for e in merged_entries]

    m_inv = _build_3gram_index(m_toks)
    m_cands = _extract_candidate_pairs_from_inverted(m_inv, max_df=GLOBAL_SHINGLE_MAX_DF)

    # For each eligible short entry, pick its single best longer container
    best_container: dict[int, tuple[tuple[tuple[int, int, int], float, int], int, float, float, int]] = {}

    for a, b in m_cands:
        if m_ncls[a] != m_ncls[b]:
            continue  # Decision #4 strictly enforced!
        la, lb = len(m_toks[a]), len(m_toks[b])
        if la == lb:
            continue
        short_i, long_i = (a, b) if la < lb else (b, a)
        short_len, long_len = len(m_toks[short_i]), len(m_toks[long_i])
        if short_len < SUBSET_MIN_SHORT_TOKENS:
            continue
        len_ratio = short_len / long_len
        if len_ratio >= SUBSET_MAX_LEN_RATIO:
            continue

        s_set, l_set = m_sets[short_i], m_sets[long_i]
        shared = len(s_set & l_set)
        if shared < SUBSET_MIN_SHORT_TOKENS:
            continue
        cont = shared / len(s_set)
        if cont < SUBSET_CONTAINMENT:
            continue

        s_rep, l_rep = merged_entries[short_i]["rep"], merged_entries[long_i]["rep"]
        uniq_short = len(s_set - l_set)

        # Guard 4a: Sahabi compatibility OR >= 8 shared tokens with <= 1 unique token in short
        sah_ok = sahabi_compatible(
            s_rep.get("sahabi_name") or "", l_rep.get("sahabi_name") or "", allow_unknown=True
        )
        if not (sah_ok or (shared >= SUBSET_DIFF_SAHABI_MIN_SHARED and uniq_short <= SUBSET_DIFF_SAHABI_MAX_UNIQ)):
            _record_rejected(
                "احتواء مرفوض لاختلاف الصحابي (<8 كلمات مشتركة أو زيادة)",
                s_rep,
                l_rep,
                shared / len(s_set | l_set),
                len_ratio,
                cont,
            )
            continue

        # Guard 4b: Grade monotonicity (never hide a sahih short narration inside a weaker-grade superset!)
        if GRADE_SCORE.get(l_rep["grade_tier"], 0) < GRADE_SCORE.get(s_rep["grade_tier"], 0):
            _record_rejected(
                "احتواء مرفوض لحماية الدرجة الأعلى (صحيح داخل أضعف)",
                s_rep,
                l_rep,
                shared / len(s_set | l_set),
                len_ratio,
                cont,
            )
            continue

        # Guard 4c: Sahihayn Primacy Guard (never fold Bukhari/Muslim into non-Sahihayn superset!)
        if is_sahihayn_immune(s_rep) and not is_sahihayn_immune(l_rep):
            _record_rejected(
                "احتواء مرفوض لحصانة وأولوية الصحيحين -> يُربط بالعنقود",
                s_rep,
                l_rep,
                shared / len(s_set | l_set),
                len_ratio,
                cont,
            )
            continue

        rank_key = (m_scores[long_i], cont, shared)
        prev = best_container.get(short_i)
        if prev is None or rank_key > prev[0]:
            best_container[short_i] = (rank_key, long_i, cont, len_ratio, shared)

    # Resolve any subset chain A -> B -> C to root container C (checking direct containment >= 0.88)
    resolved_subset_target: dict[int, tuple[int, float, float, int]] = {}
    for short_i, (_, target_i, cont, lr, sh) in best_container.items():
        cur = target_i
        visited = {short_i, cur}
        while cur in best_container:
            nxt = best_container[cur][1]
            if nxt in visited:
                break
            visited.add(nxt)
            cur = nxt
        if cur != target_i:
            # Verify direct containment against final root container
            sh_dir = len(m_sets[short_i] & m_sets[cur])
            cont_dir = sh_dir / len(m_sets[short_i])
            lr_dir = len(m_toks[short_i]) / len(m_toks[cur])
            s_rep, c_rep = merged_entries[short_i]["rep"], merged_entries[cur]["rep"]
            if (
                cont_dir >= SUBSET_DIRECT_CHAIN_CONTAINMENT
                and GRADE_SCORE.get(c_rep["grade_tier"], 0) >= GRADE_SCORE.get(s_rep["grade_tier"], 0)
                and not (is_sahihayn_immune(s_rep) and not is_sahihayn_immune(c_rep))
            ):
                resolved_subset_target[short_i] = (cur, cont_dir, lr_dir, sh_dir)
            else:
                continue
        else:
            resolved_subset_target[short_i] = (target_i, cont, lr, sh)

    # Apply Safe Subset folding
    subset_folded_idxs = set(resolved_subset_target.keys())
    subset_sample_books: Counter[int] = Counter()

    for short_i, (long_i, cont, lr, sh) in resolved_subset_target.items():
        s_ent = merged_entries[short_i]
        l_ent = merged_entries[long_i]
        s_rep, l_rep = s_ent["rep"], l_ent["rep"]

        # Merge short_i primary citation + all its folded citations into long_i
        s_sah = (s_rep.get("sahabi_name") or "").strip()
        l_sah = (l_rep.get("sahabi_name") or "").strip()
        diff_sah = bool(
            s_sah
            and not is_bare_kinship(s_sah)
            and l_sah
            and not sahabi_compatible(l_sah, s_sah, allow_unknown=True)
        )
        scit = _make_citation_dict(s_rep, relation="مختصر", include_sahabi=diff_sah)
        sck = _citation_dedup_key(scit)
        if sck != l_ent["rep_primary_key"]:
            l_ent["citations_map"].setdefault(sck, scit)
        for ck, cval in s_ent["citations_map"].items():
            if ck != l_ent["rep_primary_key"]:
                l_ent["citations_map"].setdefault(ck, cval)
        l_ent["local_cl_keys"].update(s_ent["local_cl_keys"])
        l_ent["member_count"] += s_ent["member_count"]

        # Collect 10 diverse Subset-Superset audit samples
        if (
            len(samples["subset_fold"]) < 10
            and subset_sample_books[int(s_rep["book_id"])] < 2
        ):
            subset_sample_books[int(s_rep["book_id"])] += 1
            samples["subset_fold"].append(
                {
                    "long_cite": _format_cite(l_rep),
                    "short_cite": _format_cite(s_rep),
                    "cont": round(cont, 3),
                    "lr": round(lr, 3),
                    "shared": sh,
                    "long_snip": _snippet(l_rep.get("matn_original") or "", 90),
                    "short_snip": _snippet(s_rep.get("matn_original") or "", 80),
                }
            )

    # Compact surviving entries & map old indices -> final indices
    final_entries: list[dict[str, Any]] = []
    merged_to_final: dict[int, int] = {}
    for mi, ent in enumerate(merged_entries):
        if mi in subset_folded_idxs:
            continue
        merged_to_final[mi] = len(final_entries)
        final_entries.append(ent)
    # Map folded subset entries to their final container index for forced cluster tracking
    for short_i, (long_i, _, _, _) in resolved_subset_target.items():
        if long_i in merged_to_final:
            merged_to_final[short_i] = merged_to_final[long_i]

    f_len = len(final_entries)

    # =========================================================================
    # B3.3 — Global Clustering (`gc_00001...`) + Mega-Cluster Cohesion Cap (<= 25)
    # =========================================================================
    f_toks = [content_tokens(e["rep"].get("matn_clean") or "") for e in final_entries]
    f_sets = [frozenset(tl) for tl in f_toks]
    f_sorted = [" ".join(sorted(tl)) for tl in f_toks]
    f_ncls = [narration_class(e["rep"].get("narration_type") or "marfu") for e in final_entries]
    f_scores = [global_representative_score(e["rep"]) for e in final_entries]

    c_uf = _UnionFind(f_len)
    cross_class_pairs: set[tuple[int, int]] = set()

    # 1) Surviving intra-book local_cluster_id links
    local_cl_to_finals: dict[tuple[int, str], list[int]] = defaultdict(list)
    for fi, ent in enumerate(final_entries):
        for lck in ent["local_cl_keys"]:
            local_cl_to_finals[lck].append(fi)
    for flist in local_cl_to_finals.values():
        if len(flist) > 1:
            first = flist[0]
            for other in flist[1:]:
                c_uf.union(first, other)

    # 2) Forced links from Decision #4 exact-hash conflicts & Drift Guard splits
    for oa, ob in forced_cluster_record_pairs:
        fa = merged_to_final.get(orig_idx_to_merged.get(oa, -1))
        fb = merged_to_final.get(orig_idx_to_merged.get(ob, -1))
        if fa is not None and fb is not None and fa != fb:
            c_uf.union(fa, fb)
            if f_ncls[fa] != f_ncls[fb]:
                cross_class_pairs.add((min(fa, fb), max(fa, fb)))

    # 3) Global 3-gram variant & cross-class (marfu vs mawquf/maqtu) cluster edges
    f_inv = _build_3gram_index(f_toks)
    f_cands = _extract_candidate_pairs_from_inverted(f_inv, max_df=GLOBAL_SHINGLE_MAX_DF)

    for a, b in f_cands:
        la, lb = len(f_toks[a]), len(f_toks[b])
        if la < MIN_SEMANTIC_TOKENS or lb < MIN_SEMANTIC_TOKENS:
            continue
        sim, lr, cont, sh = fast_pair_metrics(
            f_toks[a], f_sets[a], f_sorted[a], f_toks[b], f_sets[b], f_sorted[b]
        )
        if sh < CLUSTER_MIN_SHARED:
            continue
        if f_ncls[a] == f_ncls[b]:
            if sim >= CLUSTER_SIM_MIN or cont >= CLUSTER_CONTAINMENT_MIN:
                c_uf.union(a, b)
        else:
            # Decision #4: link marfu/qudsi with mawquf/maqtu via cluster_id WITHOUT merging!
            if sim >= CLUSTER_CROSS_CLASS_SIM or cont >= CLUSTER_CROSS_CLASS_CONT:
                c_uf.union(a, b)
                cross_class_pairs.add((min(a, b), max(a, b)))

    # Form components and apply Mega-Cluster Cohesion Cap (size > 25)
    raw_clusters: dict[int, list[int]] = defaultdict(list)
    for fi in range(f_len):
        raw_clusters[c_uf.find(fi)].append(fi)

    final_clusters: list[list[int]] = []
    mega_clusters_split = 0

    for comp in raw_clusters.values():
        if len(comp) < 2:
            continue
        if len(comp) <= MAX_CLUSTER_SIZE:
            final_clusters.append(comp)
            continue

        # Mega-cluster (> 25): partition greedily around highest-authority anchors using direct similarity
        mega_clusters_split += 1
        unassigned = sorted(comp, key=lambda idx: f_scores[idx], reverse=True)
        while unassigned:
            anchor = unassigned.pop(0)
            bucket = [anchor]
            still_left: list[int] = []
            # Sort candidates by direct similarity to anchor so closest narrations join first
            scored_rem: list[tuple[float, float, int]] = []
            for idx in unassigned:
                sim, lr, cont, sh = fast_pair_metrics(
                    f_toks[anchor], f_sets[anchor], f_sorted[anchor], f_toks[idx], f_sets[idx], f_sorted[idx]
                )
                is_direct = (
                    (f_ncls[anchor] == f_ncls[idx] and sh >= CLUSTER_MIN_SHARED and (sim >= CLUSTER_SIM_MIN or cont >= CLUSTER_CONTAINMENT_MIN))
                    or (f_ncls[anchor] != f_ncls[idx] and sh >= CLUSTER_MIN_SHARED and (sim >= CLUSTER_CROSS_CLASS_SIM or cont >= CLUSTER_CROSS_CLASS_CONT))
                    or ((min(anchor, idx), max(anchor, idx)) in cross_class_pairs)
                )
                if is_direct:
                    scored_rem.append((sim, cont, idx))
                else:
                    still_left.append(idx)
            scored_rem.sort(reverse=True)
            for _, _, idx in scored_rem:
                if len(bucket) < MAX_CLUSTER_SIZE:
                    bucket.append(idx)
                else:
                    still_left.append(idx)
            if len(bucket) >= 2:
                final_clusters.append(bucket)
            unassigned = still_left

    # Assign deterministic global cluster IDs (`gc_00001`, `gc_00002`, ...)
    final_cluster_ids: list[str | None] = [None] * f_len
    marfu_mawquf_clusters_count = 0
    max_cluster_size_observed = 0

    # Sort clusters deterministically by top representative score / book_id
    final_clusters.sort(
        key=lambda cl: (
            min(int(final_entries[i]["rep"]["book_id"]) for i in cl),
            min(int(final_entries[i]["rep"].get("hadith_num_int") or 9999999) for i in cl),
        )
    )

    for seq, cl in enumerate(final_clusters, start=1):
        cid = f"gc_{seq:05d}"
        cl_sorted = sorted(cl, key=lambda idx: f_scores[idx], reverse=True)
        max_cluster_size_observed = max(max_cluster_size_observed, len(cl_sorted))
        for fi in cl_sorted:
            final_cluster_ids[fi] = cid

        cls_set = {f_ncls[fi] for fi in cl_sorted}
        is_mm = "prophetic" in cls_set and ("mawquf" in cls_set or "maqtu" in cls_set)
        if is_mm:
            marfu_mawquf_clusters_count += 1
            if len(samples["clusters_marfu_mawquf"]) < 5:
                prop_i = next(fi for fi in cl_sorted if f_ncls[fi] == "prophetic")
                ath_i = next(fi for fi in cl_sorted if f_ncls[fi] in ("mawquf", "maqtu"))
                samples["clusters_marfu_mawquf"].append(
                    {
                        "cluster_id": cid,
                        "size": len(cl_sorted),
                        "a_cite": _format_cite(final_entries[prop_i]["rep"]),
                        "a_type": final_entries[prop_i]["rep"]["narration_type"],
                        "b_cite": _format_cite(final_entries[ath_i]["rep"]),
                        "b_type": final_entries[ath_i]["rep"]["narration_type"],
                        "a_snip": _snippet(final_entries[prop_i]["rep"].get("matn_original") or "", 80),
                        "b_snip": _snippet(final_entries[ath_i]["rep"].get("matn_original") or "", 80),
                    }
                )
        else:
            # Prefer cross-book verbal ziyadat cluster samples (size 2..6)
            books_in_cl = {int(final_entries[fi]["rep"]["book_id"]) for fi in cl_sorted}
            if len(samples["clusters_ziyadat"]) < 5 and len(books_in_cl) >= 2 and 2 <= len(cl_sorted) <= 8:
                a_i, b_i = cl_sorted[0], next(fi for fi in cl_sorted[1:] if int(final_entries[fi]["rep"]["book_id"]) != int(final_entries[cl_sorted[0]]["rep"]["book_id"]))
                samples["clusters_ziyadat"].append(
                    {
                        "cluster_id": cid,
                        "size": len(cl_sorted),
                        "a_cite": _format_cite(final_entries[a_i]["rep"]),
                        "b_cite": _format_cite(final_entries[b_i]["rep"]),
                        "a_snip": _snippet(final_entries[a_i]["rep"].get("matn_original") or "", 85),
                        "b_snip": _snippet(final_entries[b_i]["rep"].get("matn_original") or "", 85),
                    }
                )

    # =========================================================================
    # B3.4 — Build FinalHadithRow Objects + Verify All Hard Invariants
    # =========================================================================
    final_rows: list[FinalHadithRow] = []
    output_unique_cit_keys: set[tuple[Any, ...]] = set()
    book_rep_counts: Counter[int] = Counter()
    book_folded_counts: Counter[int] = Counter()

    marfu_mawquf_merge_violations = 0
    legacy_stage_a_cross_class = 0
    sahihayn_violations = 0
    bad_mukhtalaf = 0
    empty_matn = 0
    markup_leaks = 0

    for fi, ent in enumerate(final_entries):
        rep = ent["rep"]
        rep_cls = narration_class(rep.get("narration_type") or "marfu")
        # Check Decision #4 invariant on EVERY citation folded by B3 (separate from legacy Stage A internal_takhrij)
        for c in ent["citations_map"].values():
            c_cls = narration_class(c.get("narration_type") or "marfu")
            if c_cls != rep_cls:
                if c.get("_from_stage_a_internal"):
                    legacy_stage_a_cross_class += 1
                else:
                    marfu_mawquf_merge_violations += 1

        # Track unique output citation keys for Zero Citation Loss proof
        output_unique_cit_keys.add(ent["rep_primary_key"])
        book_rep_counts[int(rep["book_id"])] += 1
        for ck, cval in ent["citations_map"].items():
            output_unique_cit_keys.add(ck)
            book_folded_counts[int(cval["book_id"])] += 1

        weaks_list = list(rep.get("grade_weakened_list") or [])
        grade_weakened_by = format_mukhtalaf_weakeners(weaks_list, max_items=MAX_WEAKENERS) if rep["grade_tier"] == "mukhtalaf" else ""

        if int(rep["book_id"]) in (1681, 1727) and rep["narration_type"] in ("marfu", "qudsi") and rep["grade_tier"] != "sahih":
            sahihayn_violations += 1
        if rep["grade_tier"] == "mukhtalaf" and (
            not (rep.get("grade_authenticated_by") or "").strip()
            or not (1 <= len(weaks_list) <= MAX_WEAKENERS)
        ):
            bad_mukhtalaf += 1
        if not (rep.get("matn_clean") or "").strip():
            empty_matn += 1
        if RESIDUAL_MARKUP_RE.search(rep.get("matn_clean") or ""):
            markup_leaks += 1

        clean_takhrij = _strip_internal_citation_keys(list(ent["citations_map"].values()))
        frow = FinalHadithRow(
            book_id=int(rep["book_id"]),
            hadith_num=rep.get("hadith_num"),
            hadith_num_int=rep.get("hadith_num_int"),
            vol=rep.get("vol"),
            page_num=rep.get("page_num"),
            chapter_ar=rep.get("chapter_ar") or "",
            chapter_clean=normalize_ar(rep.get("chapter_ar") or ""),
            sahabi_name=rep.get("sahabi_name") or "",
            sahabi_clean=normalize_ar(rep.get("sahabi_name") or ""),
            matn_original=rep.get("matn_original") or "",
            matn_clean=rep.get("matn_clean") or "",
            matn_word_count=int(rep.get("matn_word_count") or 0),
            matn_hash=rep.get("matn_hash") or "",
            grade_tier=rep["grade_tier"],
            grade_authenticated_by=rep.get("grade_authenticated_by") or "",
            grade_weakened_by=grade_weakened_by,
            grade_note_ar=rep.get("grade_note_ar") or "",
            narration_type=rep.get("narration_type") or "marfu",
            takhrij_other_sources=clean_takhrij,
            ziyadat=[],
            cluster_id=final_cluster_ids[fi],
        )
        final_rows.append(frow)

    missing_citation_keys = len(input_unique_cit_keys - output_unique_cit_keys)

    # Golden Case Inspection Helper (for 15c_stage_b_dedupe_report.md)
    golden = _inspect_golden_cases(final_rows)

    per_book_stats: list[dict[str, Any]] = []
    for bid in sorted(book_meta.keys(), key=lambda x: (book_meta[x]["tier"], x)):
        bm = book_meta[bid]
        in_r = bm["input_rows"]
        rep_r = book_rep_counts.get(bid, 0)
        fold_c = book_folded_counts.get(bid, 0)
        per_book_stats.append(
            {
                **bm,
                "rep_rows": rep_r,
                "folded_citations": fold_c,
                "citation_count": rep_r + fold_c,
                "reduction_pct": round((in_r - rep_r) * 100.0 / max(1, in_r), 1),
            }
        )

    elapsed = time.perf_counter() - t0
    stats = {
        "elapsed_sec": round(elapsed, 2),
        "rapidfuzz": HAS_RAPIDFUZZ,
        "input_rows": n,
        "after_strict_merge": m_len,
        "strict_folded_rows": strict_folded_rows,
        "exact_merges": exact_merges,
        "near_merges": near_merges,
        "short_exact_merges": short_exact_merges,
        "majma_explicit_folds": majma_explicit_folds,
        "drift_ejected_count": drift_ejected_count,
        "subset_folded_rows": len(subset_folded_idxs),
        "output_rows": len(final_rows),
        "total_reduction_pct": round((n - len(final_rows)) * 100.0 / max(1, n), 1),
        "total_input_citations_raw": total_input_citations,
        "unique_input_citations": len(input_unique_cit_keys),
        "unique_output_citations": len(output_unique_cit_keys),
        "missing_citation_keys": missing_citation_keys,
        "total_takhrij_entries": sum(len(r.takhrij_other_sources) for r in final_rows),
        "clusters_count": len(final_clusters),
        "clustered_rows_count": sum(1 for cid in final_cluster_ids if cid is not None),
        "marfu_mawquf_clusters_count": marfu_mawquf_clusters_count,
        "mega_clusters_split": mega_clusters_split,
        "max_cluster_size": max_cluster_size_observed,
        "grade_counts": dict(Counter(r.grade_tier for r in final_rows)),
        "type_counts": dict(Counter(r.narration_type for r in final_rows)),
        "marfu_mawquf_merge_violations": marfu_mawquf_merge_violations,
        "legacy_stage_a_cross_class": legacy_stage_a_cross_class,
        "sahihayn_violations": sahihayn_violations,
        "bad_mukhtalaf": bad_mukhtalaf,
        "empty_matn": empty_matn,
        "markup_leaks": markup_leaks,
        "per_book": per_book_stats,
    }
    return B3Result(rows=final_rows, stats=stats, samples=samples, golden=golden)


def _locate_in_final(
    rows: list[FinalHadithRow], bid: int, hnum: str
) -> dict[str, Any]:
    """Find whether (book_id, hadith_num) is a top-level row or folded inside takhrij_other_sources."""
    for r in rows:
        if r.book_id == bid and str(r.hadith_num or "") == hnum:
            return {
                "status": "TOP_LEVEL",
                "rep": f"{r.book_id}#{r.hadith_num}",
                "grade": r.grade_tier,
                "type": r.narration_type,
                "cluster_id": r.cluster_id,
                "folded_count": len(r.takhrij_other_sources),
                "folded_preview": [
                    f"{c['book_id']}#{c['hadith_num']}({c['relation']})"
                    for c in r.takhrij_other_sources[:6]
                ],
                "snippet": _snippet(r.matn_original, 85),
            }
    for r in rows:
        for c in r.takhrij_other_sources:
            if int(c.get("book_id") or 0) == bid and str(c.get("hadith_num") or "") == hnum:
                return {
                    "status": f"FOLDED({c.get('relation', '')})",
                    "rep": f"{r.book_id}#{r.hadith_num}",
                    "grade": r.grade_tier,
                    "type": r.narration_type,
                    "cluster_id": r.cluster_id,
                    "folded_count": len(r.takhrij_other_sources),
                    "snippet": _snippet(r.matn_original, 85),
                }
    return {"status": "NOT_FOUND"}


def _inspect_golden_cases(rows: list[FinalHadithRow]) -> dict[str, Any]:
    tasbih_targets = [
        (1681, "843", "البخاري #843 (فقراء المهاجرين)"),
        (1727, "595", "مسلم #595 (فقراء المهاجرين الأتم)"),
        (1727, "597", "مسلم #597 (تمام المائة)"),
        (25794, "8834", "أحمد #8834 (مطابق مسلم #597)"),
        (61, "16915", "مجمع الزوائد #16915 (مطابق مسلم #597)"),
        (1446, "750", "ابن خزيمة #750 (مطابق مسلم #597)"),
    ]
    camel_targets = [
        (1727, "360", "مسلم #360 (جابر بن سمرة - لحوم الإبل)"),
        (1446, "31", "ابن خزيمة #31 (مطابق مسلم #360)"),
        (117359, "184", "أبو داود #184 (البراء بن عازب - لحوم الإبل)"),
        (25794, "18538", "أحمد #18538 (البراء - مختصر أبي داود #184)"),
        (98138, "494", "ابن ماجه #494 (البراء - مختصر أبي داود #184)"),
        (117359, "493", "أبو داود #493 (الصلاة في مبارك الإبل)"),
        (1363, "348", "الترمذي #348 (أبو هريرة - أعطان الإبل)"),
    ]
    tier3_targets = [
        (1446, "2259", "ابن خزيمة #2259 ↔ البخاري #57"),
        (1446, "683", "ابن خزيمة #683 ↔ البخاري #820"),
        (1200, "1120", "المستدرك #1120 ↔ البخاري #963"),
        (1446, "1166", "ابن خزيمة #1166 ↔ البخاري #1147"),
        (1200, "7367", "المستدرك #7367 ↔ مسلم #1054"),
    ]
    mm_pairs = [
        ((1681, "939"), (98138, "1099"), "البخاري #939 (marfu) ↔ ابن ماجه #1099 (mawquf)"),
        ((1681, "1760"), (21795, "1975"), "البخاري #1760 (marfu) ↔ الدارمي #1975 (mawquf)"),
        ((1681, "3684"), (1200, "4538"), "البخاري #3684 (marfu) ↔ المستدرك #4538 (mawquf)"),
        ((1681, "5208"), (1363, "1169"), "البخاري #5208 (marfu) ↔ الترمذي #1169 (mawquf)"),
        ((1727, "378/4"), (1363, "191"), "مسلم #378/4 (marfu) ↔ الترمذي #191 (mawquf)"),
    ]

    return {
        "tasbih": [(lbl, _locate_in_final(rows, b, h)) for b, h, lbl in tasbih_targets],
        "camel": [(lbl, _locate_in_final(rows, b, h)) for b, h, lbl in camel_targets],
        "tier3": [(lbl, _locate_in_final(rows, b, h)) for b, h, lbl in tier3_targets],
        "marfu_mawquf": [
            (lbl, _locate_in_final(rows, a[0], a[1]), _locate_in_final(rows, b[0], b[1]))
            for a, b, lbl in mm_pairs
        ],
    }


def _atomic_write_jsonl(path: Path, rows: list[FinalHadithRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r.to_dict(), ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _write_b3_report(res: B3Result, path: Path = B3_REPORT_PATH) -> None:
    st = res.stats
    smp = res.samples
    g = res.golden

    g2 = st["marfu_mawquf_merge_violations"] == 0 and st["marfu_mawquf_clusters_count"] >= 20
    g3 = st["missing_citation_keys"] == 0
    g5 = (
        st["sahihayn_violations"] == 0
        and st["bad_mukhtalaf"] == 0
        and st["empty_matn"] == 0
        and st["markup_leaks"] == 0
    )
    all_pass = g2 and g3 and g5

    lines: list[str] = []
    w = lines.append
    w("# تقرير تدقيق محرك الدمج العالمي والاحتواء والعنقدة (`Stage B3 — Global Dedupe & Clustering Audit`)")
    w("")
    w(
        f"> **الحالة الآلية:** **{'✅ PASS — READY FOR AUDIT' if all_pass else '❌ NEEDS REVIEW'}** | "
        f"**المدخلات (`b2_graded`):** `{st['input_rows']:,}` | "
        f"**المخرجات (`b3_final_rows`):** **`{st['output_rows']:,}`** (تقليص **`{st['total_reduction_pct']}%`**) | "
        f"**الزمن:** `{st['elapsed_sec']:.2f}s` (`rapidfuzz={st['rapidfuzz']}`)"
    )
    w("")
    w("---")
    w("")
    w("## 1. التحقق الآلي من بوابات اعتماد `B3`")
    w("")
    w("| البوابة | المعيار | النتيجة الفعلية | الحالة |")
    w("| --- | --- | --- | :-: |")
    w(
        f"| **بوابة 2: حاجز الرفع والوقف (قرار #4)** | `0` دمج بين مرفوع وموقوف/مقطوع + ربط بـ `cluster_id` | "
        f"`violations={st['marfu_mawquf_merge_violations']}` | عناقيد رفع/وقف: **`{st['marfu_mawquf_clusters_count']:,}`** | {'✅' if g2 else '❌'} |"
    )
    w(
        f"| **بوابة 3: حفظ جميع المواضع (`Zero Citation Loss`)** | `0` موضع مفقود من الـ `90,933` | "
        f"فريد دخل=`{st['unique_input_citations']:,}` ← فريد خرج=`{st['unique_output_citations']:,}` (`missing={st['missing_citation_keys']}`) | {'✅' if g3 else '❌'} |"
    )
    w(
        f"| **بوابة 5: حصانة الصحيحين والنظافة** | `0` مخالفات / تسربات / متون فارغة | "
        f"`sahihayn={st['sahihayn_violations']}`, `bad_mukh={st['bad_mukhtalaf']}`, `empty={st['empty_matn']}`, `markup={st['markup_leaks']}` | {'✅' if g5 else '❌'} |"
    )
    w("")
    w(
        f"- **تفصيل التقليص:** `Strict Merge` طوى **`{st['strict_folded_rows']:,}`** صفاً "
        f"(`exact={st['exact_merges']:,}`, `near={st['near_merges']:,}`, `majma_ahmad_fold={st['majma_explicit_folds']:,}`, `short_exact={st['short_exact_merges']:,}`، "
        f"مع فصل **`{st['drift_ejected_count']:,}`** بحاجز الانجراف المتعدي) + `Safe Subset (مختصر)` طوى **`{st['subset_folded_rows']:,}`** صفاً."
    )
    w(
        f"- **العنقدة العالمية (`cluster_id`):** **`{st['clusters_count']:,}`** عنقوداً تضم **`{st['clustered_rows_count']:,}`** صفاً "
        f"(أقصى حجم عنقود=`{st['max_cluster_size']}` `<= 25`، مع تفكيك **`{st['mega_clusters_split']:,}`** عنقود كبير بحاجز التماسك)."
    )
    w(
        f"- **توزيع الدرجات النهائي:** `sahih={st['grade_counts'].get('sahih',0):,}` | "
        f"`hasan={st['grade_counts'].get('hasan',0):,}` | "
        f"`mukhtalaf={st['grade_counts'].get('mukhtalaf',0):,}` | "
        f"`unknown={st['grade_counts'].get('unknown',0):,}`"
    )
    w(
        f"- **توزيع الأنواع النهائي:** `marfu={st['type_counts'].get('marfu',0):,}` | "
        f"`qudsi={st['type_counts'].get('qudsi',0):,}` | "
        f"`muallaq={st['type_counts'].get('muallaq',0):,}` | "
        f"`mawquf={st['type_counts'].get('mawquf',0):,}` | "
        f"`maqtu={st['type_counts'].get('maqtu',0):,}`"
    )
    w("")
    w("---")
    w("")
    w("## 2. جدول التقليص وحساب المواضع لكل كتاب (`14` كتاباً)")
    w("")
    w("| الكتاب | `id` | `T` | قبل الدمج | ممثّل في `hadiths` | مطوي في `takhrij` | إجمالي المواضع (`citation_count`) | نسبة التقليص |")
    w("| --- | ---: | :-: | ---: | ---: | ---: | ---: | ---: |")
    for b in st["per_book"]:
        w(
            f"| {b['book_name']} | `{b['book_id']}` | {b['tier']} | {b['input_rows']:,} | "
            f"**{b['rep_rows']:,}** | {b['folded_citations']:,} | {b['citation_count']:,} | `{b['reduction_pct']:.1f}%` |"
        )
    w(
        f"| **الإجمالي (`14` كتاباً)** | — | — | **{st['input_rows']:,}** | **{st['output_rows']:,}** | "
        f"**{st['total_takhrij_entries']:,}** | **{st['output_rows'] + st['total_takhrij_entries']:,}** | **`{st['total_reduction_pct']:.1f}%`** |"
    )
    w("")
    w("---")
    w("")
    w("## 3. التحقق من الحالات الذهبية (`Golden Cases Verification`)")
    w("")
    w("### أ. الحالة الذهبية 1 — حديث التسبيح دبر الصلوات (`تمام المائة` محفوظة بلا تكرار)")
    for lbl, info in g["tasbih"]:
        w(
            f"- **{lbl}:** `{info['status']}` ← الممثّل `{info.get('rep', '-')}` | الدرجة `{info.get('grade', '-')}` | "
            f"`cluster_id={info.get('cluster_id')}` | مواضع مطوية=`{info.get('folded_count', 0)}` "
            f"{info.get('folded_preview', '')}"
        )
    w("")
    w("### ب. الحالة الذهبية 2 — الوضوء من لحوم الإبل والصلاة في مباركها")
    for lbl, info in g["camel"]:
        w(
            f"- **{lbl}:** `{info['status']}` ← الممثّل `{info.get('rep', '-')}` | الدرجة `{info.get('grade', '-')}` | "
            f"`cluster_id={info.get('cluster_id')}` | مواضع مطوية=`{info.get('folded_count', 0)}` "
            f"{info.get('folded_preview', '')}"
        )
    w("")
    w("### ج. الحالة الذهبية 3 — طيّ متطابقات الطبقة الثالثة (`1200/1446`) داخل الأصول التسعة (`Tier 1`)")
    for lbl, info in g["tier3"]:
        w(f"- **{lbl}:** `{info['status']}` ← الممثّل **`{info.get('rep', '-')}`** (`grade={info.get('grade', '-')}`)")
    w("")
    w("### د. الحالة الذهبية 4 — فصل المرفوع عن الموقوف مع ربطهما بنفس `cluster_id` (قرار #4)")
    for lbl, ia, ib in g["marfu_mawquf"]:
        same_cl = ia.get("cluster_id") is not None and ia.get("cluster_id") == ib.get("cluster_id")
        sep_ok = (
            ia.get("rep") != ib.get("rep")
            and narration_class(str(ia.get("type") or "")) != narration_class(str(ib.get("type") or ""))
        )
        w(
            f"- **{lbl}:** مرفوع=`{ia.get('status')}` (`{ia.get('rep')}`, `{ia.get('cluster_id')}`) | "
            f"موقوف=`{ib.get('status')}` (`{ib.get('rep')}`, `{ib.get('cluster_id')}`) | "
            f"**فصل وربط={'✅' if (sep_ok and same_cl) else '⚠️'}**"
        )
    w("")
    w("---")
    w("")
    w("## 4. عينات التدقيق الجنائي (`40` عينة للمراجعة البصرية)")
    w("")
    w(f"### أ. عينات الدمج الصارم (`Strict Merge` — `{len(smp['strict_merge'])}` أزواج)")
    for s in smp["strict_merge"][:10]:
        w(
            f"- الفائز **[{s['rep_cite']}]** (`{s['rep_sah']}`) ⊃ المطوي **[{s['other_cite']}]** (`{s['other_sah']}`, `{s['relation']}`, "
            f"`sim={s['sim']}`, `lr={s['lr']}`): `{s['snippet']}`"
        )
    w("")
    w(f"### ب. عينات الاحتواء الآمن (`Subset-Superset / مختصر` — `{len(smp['subset_fold'])}` أزواج)")
    for s in smp["subset_fold"][:10]:
        w(
            f"- الأتم **[{s['long_cite']}]** ⊃ المختصر **[{s['short_cite']}]** (`cont={s['cont']}`, `lr={s['lr']}`, `shared={s['shared']}`)\n"
            f"  - الأتم: `{s['long_snip']}`\n"
            f"  - المختصر: `{s['short_snip']}`"
        )
    w("")
    w(f"### ج. عينات العناقيد العالمية (`cluster_id` — `{len(smp['clusters_ziyadat'])}` زيادات + `{len(smp['clusters_marfu_mawquf'])}` رفع/وقف)")
    w("**1) عناقيد الزيادات اللفظية المستقلة:**")
    for s in smp["clusters_ziyadat"][:5]:
        w(
            f"- **`{s['cluster_id']}`** (`size={s['size']}`): **[{s['a_cite']}]** (`{s['a_snip']}`) ↔ **[{s['b_cite']}]** (`{s['b_snip']}`)"
        )
    w("**2) عناقيد تعارض الرفع والوقف (قرار #4):**")
    for s in smp["clusters_marfu_mawquf"][:5]:
        w(
            f"- **`{s['cluster_id']}`** (`size={s['size']}`): **[{s['a_cite']} `{s['a_type']}`]** (`{s['a_snip']}`) ↔ "
            f"**[{s['b_cite']} `{s['b_type']}`]** (`{s['b_snip']}`)"
        )
    w("")
    w(f"### د. أزواج متقاربة رُفِض دمجها (`{min(10, len(smp['rejected_pairs']))}` أزواج — التحقق من دقة الحواجز)")
    for s in smp["rejected_pairs"][:10]:
        w(
            f"- **[{s['reason']}]** ({s['a_cite']} `{s['a_type']}` ↔ {s['b_cite']} `{s['b_type']}` | `sim={s['sim']}`, `lr={s['lr']}`, `cont={s['cont']}`)\n"
            f"  - أ: `{s['a_snip']}` | ب: `{s['b_snip']}`"
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def run_b3_pipeline(
    *,
    b2_graded_path: Path = B2_GRADED_PATH,
    final_rows_out: Path = B3_FINAL_ROWS_PATH,
    report_out: Path = B3_REPORT_PATH,
) -> B3Result:
    if not b2_graded_path.exists():
        raise FileNotFoundError(f"Missing B2 checkpoint: {b2_graded_path}. Run global_grading.py first.")
    b2_records = [json.loads(ln) for ln in b2_graded_path.open(encoding="utf-8") if ln.strip()]
    res = run_global_dedupe_on_records(b2_records)
    _atomic_write_jsonl(final_rows_out, res.rows)
    _write_b3_report(res, report_out)
    return res


def main() -> int:
    res = run_b3_pipeline()
    st = res.stats
    print(
        f"=== B3 GLOBAL DEDUPE & CLUSTERING COMPLETE ({st['elapsed_sec']:.2f}s, rapidfuzz={st['rapidfuzz']}) ===\n"
        f"Input={st['input_rows']:,} -> AfterStrict={st['after_strict_merge']:,} (folded={st['strict_folded_rows']:,}, drift_ejected={st['drift_ejected_count']:,}) "
        f"-> Final={st['output_rows']:,} (subset_folded={st['subset_folded_rows']:,}, total_reduction={st['total_reduction_pct']}%)\n"
        f"Citations: unique_in={st['unique_input_citations']:,}, unique_out={st['unique_output_citations']:,}, missing={st['missing_citation_keys']}, takhrij_entries={st['total_takhrij_entries']:,}\n"
        f"Clusters={st['clusters_count']:,} (rows={st['clustered_rows_count']:,}, max_size={st['max_cluster_size']}, mega_split={st['mega_clusters_split']}, marfu_mawquf={st['marfu_mawquf_clusters_count']})\n"
        f"Grades: {st['grade_counts']} | Types: {st['type_counts']}\n"
        f"Violations: mm_merge={st['marfu_mawquf_merge_violations']}, sahihayn={st['sahihayn_violations']}, bad_mukh={st['bad_mukhtalaf']}, empty={st['empty_matn']}, markup={st['markup_leaks']}\n"
        f"Output: {B3_FINAL_ROWS_PATH}\n"
        f"Report: {B3_REPORT_PATH}"
    )
    if (
        st["marfu_mawquf_merge_violations"]
        or st["missing_citation_keys"]
        or st["sahihayn_violations"]
        or st["bad_mukhtalaf"]
        or st["empty_matn"]
        or st["markup_leaks"]
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
