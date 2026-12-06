from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import difflib
from typing import Any

from scripts.pipeline.common_models import RawExtractedItem

# Strict intra-book thresholds (Stage A - 2C):
# Only collapse exact / near-exact duplicates within the same book; keep materially
# different wordings intact and linked via local_cluster_id for Global Phase 3.
MERGE_SIM_THRESHOLD = 0.90
MERGE_LEN_RATIO = 0.85
MERGE_MIN_SHARED_TOKENS = 4

CLUSTER_SIM_MIN = 0.55
CLUSTER_CONTAINMENT_MIN = 0.88
CLUSTER_MIN_SHARED_TOKENS = 4
SHINGLE_MAX_DF = 400

STOP_WORDS: frozenset[str] = frozenset(
    {
        "في", "من", "الي", "علي", "عن", "ان", "انه", "انها", "انهم", "ما", "لا", "لم", "لن",
        "قد", "كان", "كانت", "وكان", "ثم", "او", "و", "ف", "ب", "ل", "هذا", "هذه", "ذلك",
        "تلك", "الذي", "التي", "الذين", "هو", "هي", "هم", "قال", "فقال", "قالت", "يقول",
        "تقول", "رسول", "الله", "صلي", "عليه", "وسلم", "النبي", "رضي", "عنه", "عنها",
        "عنهما", "عنهم", "تعالي", "عز", "وجل", "يا", "ايها", "اذا", "حتي", "مع", "بين",
        "كل", "بعض", "غير", "عند", "بعد", "قبل", "الا", "اما", "فان", "وان", "ولا",
    }
)

GRADE_SCORE: dict[str, int] = {
    "sahih": 400,
    "hasan": 250,
    "mukhtalaf": 150,
    "unknown": 50,
    "daif_consensus": -500,
}

TYPE_SCORE: dict[str, int] = {
    "marfu": 150,
    "qudsi": 150,
    "muallaq": 20,
    "mawquf": -50,
    "maqtu": -200,
}


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


@dataclass(slots=True)
class LocalDedupeResult:
    items: list[RawExtractedItem]
    stats: dict[str, int]
    sample_merged_pairs: list[dict[str, Any]] = field(default_factory=list)
    sample_clusters: list[dict[str, Any]] = field(default_factory=list)


def content_tokens(matn_clean: str) -> list[str]:
    return [tok for tok in matn_clean.split() if len(tok) >= 2 and tok not in STOP_WORDS]


def token_sort_similarity(tokens_a: list[str], tokens_b: list[str]) -> float:
    """Order-insensitive word similarity in [0.0, 1.0] using pure stdlib (or rapidfuzz if available)."""
    if not tokens_a or not tokens_b:
        return 0.0
    sa = " ".join(sorted(tokens_a))
    sb = " ".join(sorted(tokens_b))
    if sa == sb:
        return 1.0
    return difflib.SequenceMatcher(None, sa, sb).ratio()


def pair_metrics(
    tokens_a: list[str], set_a: frozenset[str], tokens_b: list[str], set_b: frozenset[str]
) -> tuple[float, float, float, int]:
    """Return (similarity, length_ratio, containment, shared_unique_tokens)."""
    if not set_a or not set_b:
        return 0.0, 0.0, 0.0, 0
    shared = len(set_a & set_b)
    if shared == 0:
        return 0.0, 0.0, 0.0, 0
    len_a, len_b = len(tokens_a), len(tokens_b)
    length_ratio = min(len_a, len_b) / max(len_a, len_b)
    containment = shared / min(len(set_a), len(set_b))
    jaccard = shared / len(set_a | set_b)
    # Fast reject before running SequenceMatcher
    if jaccard >= 0.45 or containment >= 0.75:
        tsr = token_sort_similarity(tokens_a, tokens_b)
        sim = max(jaccard, tsr)
    else:
        sim = jaccard
    return sim, length_ratio, containment, shared


def local_representative_score(item: RawExtractedItem) -> int:
    """Rank duplicates within the same book: soundest grade, marfu over muallaq, fullest Matn."""
    return (
        GRADE_SCORE.get(item.grade_tier, 0)
        + TYPE_SCORE.get(item.narration_type, 0)
        + min(item.matn_word_count, 220) * 2
        + (20 if item.sahabi_name else 0)
    )


def _build_candidate_pairs(
    token_lists: list[list[str]],
    *,
    min_shared_shingles: int = 2,
    max_df: int = SHINGLE_MAX_DF,
) -> list[tuple[int, int]]:
    inverted: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for idx, toks in enumerate(token_lists):
        if len(toks) < 3:
            continue
        seen_local: set[tuple[str, str, str]] = set()
        for i in range(len(toks) - 2):
            sh = (toks[i], toks[i + 1], toks[i + 2])
            if sh not in seen_local:
                seen_local.add(sh)
                inverted[sh].append(idx)

    # Fast integer-packed pair accumulation (exact equivalence with tuple dict, ~3x faster & less RAM on 27K+)
    shift = 20
    mask = (1 << shift) - 1
    if min_shared_shingles == 2:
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

    pair_hits: dict[int, int] = defaultdict(int)
    for postings in inverted.values():
        plen = len(postings)
        if plen < 2 or plen > max_df:
            continue
        for i in range(plen - 1):
            a_hi = postings[i] << shift
            for j in range(i + 1, plen):
                pair_hits[a_hi | postings[j]] += 1

    return [(k >> shift, k & mask) for k, hits in pair_hits.items() if hits >= min_shared_shingles]


def _to_internal_citation(item: RawExtractedItem) -> dict[str, Any]:
    return {
        "vol": item.vol,
        "page_num": item.page_num,
        "hadith_num": item.hadith_num,
        "chapter_ar": item.chapter_ar,
        "grade_tier": item.grade_tier,
        "narration_type": item.narration_type,
    }


def deduplicate_within_book(
    items: list[RawExtractedItem],
    *,
    slug: str,
    max_audit_samples: int = 10,
) -> LocalDedupeResult:
    """Run strict intra-book deduplication and variant clustering (Stage A - 2C).

    1. Collapses exact matn_hash and strict near-exact duplicates (sim >= 0.90 AND
       length_ratio >= 0.85 AND shared_tokens >= 4) into one item, preserving all folded
       locations inside `internal_takhrij`.
    2. Links materially distinct variants (0.55 <= sim < 0.90 or subset containment >= 0.88
       with length_ratio < 0.85) under a shared `local_cluster_id` WITHOUT deleting them.
    """
    n = len(items)
    if n == 0:
        return LocalDedupeResult(
            items=[],
            stats={
                "input_count": 0,
                "exact_merged": 0,
                "near_exact_merged": 0,
                "output_count": 0,
                "local_clusters_count": 0,
                "clustered_items_count": 0,
            },
        )

    uf = _UnionFind(n)
    exact_pairs = 0
    near_exact_pairs = 0
    sample_merged: list[dict[str, Any]] = []

    # 1. Exact matn_hash collapse
    by_hash: dict[str, list[int]] = defaultdict(list)
    for idx, it in enumerate(items):
        if it.matn_hash and it.matn_word_count >= 3:
            by_hash[it.matn_hash].append(idx)
    for group in by_hash.values():
        if len(group) > 1:
            first = group[0]
            for other in group[1:]:
                uf.union(first, other)
                exact_pairs += 1
                if len(sample_merged) < max_audit_samples:
                    sample_merged.append(
                        {
                            "reason": "exact_hash",
                            "similarity": 1.0,
                            "length_ratio": 1.0,
                            "a_num": items[first].hadith_num,
                            "b_num": items[other].hadith_num,
                            "a_snippet": items[first].matn_original[:140],
                            "b_snippet": items[other].matn_original[:140],
                        }
                    )

    # 2. Strict near-exact merge via 3-gram candidate pairs
    tok_lists = [content_tokens(it.matn_clean) for it in items]
    tok_sets = [frozenset(tl) for tl in tok_lists]
    tok_lens = [len(tl) for tl in tok_lists]
    set_lens = [len(ts) for ts in tok_sets]
    sorted_strs: list[str | None] = [None] * n
    candidates = _build_candidate_pairs(tok_lists, min_shared_shingles=2)

    for a, b in candidates:
        if uf.find(a) == uf.find(b):
            continue
        la, lb = tok_lens[a], tok_lens[b]
        if la == 0 or lb == 0:
            continue
        len_ratio = (la / lb) if la <= lb else (lb / la)
        if len_ratio < MERGE_LEN_RATIO:
            continue
        sa, sb = tok_sets[a], tok_sets[b]
        shared = len(sa & sb)
        if shared < MERGE_MIN_SHARED_TOKENS:
            continue
        jaccard = shared / (set_lens[a] + set_lens[b] - shared)
        if jaccard >= MERGE_SIM_THRESHOLD:
            sim = jaccard
        else:
            cont = shared / (set_lens[a] if set_lens[a] <= set_lens[b] else set_lens[b])
            if jaccard < 0.45 and cont < 0.75:
                continue
            str_a = sorted_strs[a]
            if str_a is None:
                str_a = " ".join(sorted(tok_lists[a]))
                sorted_strs[a] = str_a
            str_b = sorted_strs[b]
            if str_b is None:
                str_b = " ".join(sorted(tok_lists[b]))
                sorted_strs[b] = str_b
            if str_a == str_b:
                sim = 1.0
            else:
                sm = difflib.SequenceMatcher(None, str_a, str_b)
                if sm.real_quick_ratio() < MERGE_SIM_THRESHOLD or sm.quick_ratio() < MERGE_SIM_THRESHOLD:
                    continue
                sim = max(jaccard, sm.ratio())
                if sim < MERGE_SIM_THRESHOLD:
                    continue

        uf.union(a, b)
        near_exact_pairs += 1
        if len(sample_merged) < max_audit_samples:
            sample_merged.append(
                {
                    "reason": "near_exact",
                    "similarity": round(sim, 3),
                    "length_ratio": round(len_ratio, 3),
                    "a_num": items[a].hadith_num,
                    "b_num": items[b].hadith_num,
                    "a_snippet": items[a].matn_original[:140],
                    "b_snippet": items[b].matn_original[:140],
                }
            )

    # Fold merged groups into single representatives
    groups: dict[int, list[int]] = defaultdict(list)
    for idx in range(n):
        groups[uf.find(idx)].append(idx)

    deduped: list[RawExtractedItem] = []
    for root in sorted(groups.keys()):
        member_indices = groups[root]
        if len(member_indices) == 1:
            deduped.append(items[member_indices[0]])
            continue
        member_indices.sort(key=lambda idx: local_representative_score(items[idx]), reverse=True)
        rep = items[member_indices[0]]
        folded_citations = list(rep.internal_takhrij)
        for other_idx in member_indices[1:]:
            other = items[other_idx]
            folded_citations.append(_to_internal_citation(other))
            folded_citations.extend(other.internal_takhrij)
        rep.internal_takhrij = folded_citations
        deduped.append(rep)

    # 3. Link materially distinct variants (DO NOT DELETE) via local_cluster_id
    m = len(deduped)
    c_uf = _UnionFind(m)
    rep_tok_lists = [content_tokens(it.matn_clean) for it in deduped]
    rep_tok_sets = [frozenset(tl) for tl in rep_tok_lists]
    rep_tok_lens = [len(tl) for tl in rep_tok_lists]
    rep_set_lens = [len(ts) for ts in rep_tok_sets]
    rep_sorted_strs: list[str | None] = [None] * m
    rep_candidates = _build_candidate_pairs(rep_tok_lists, min_shared_shingles=2)

    for a, b in rep_candidates:
        if c_uf.find(a) == c_uf.find(b):
            continue
        la, lb = rep_tok_lens[a], rep_tok_lens[b]
        if la == 0 or lb == 0:
            continue
        sa, sb = rep_tok_sets[a], rep_tok_sets[b]
        shared = len(sa & sb)
        if shared < CLUSTER_MIN_SHARED_TOKENS:
            continue
        len_ratio = (la / lb) if la <= lb else (lb / la)
        min_sl = rep_set_lens[a] if rep_set_lens[a] <= rep_set_lens[b] else rep_set_lens[b]
        cont = shared / min_sl
        jaccard = shared / (rep_set_lens[a] + rep_set_lens[b] - shared)
        if jaccard >= CLUSTER_SIM_MIN or (cont >= CLUSTER_CONTAINMENT_MIN and len_ratio < MERGE_LEN_RATIO):
            c_uf.union(a, b)
            continue
        if jaccard >= 0.45 or cont >= 0.75:
            str_a = rep_sorted_strs[a]
            if str_a is None:
                str_a = " ".join(sorted(rep_tok_lists[a]))
                rep_sorted_strs[a] = str_a
            str_b = rep_sorted_strs[b]
            if str_b is None:
                str_b = " ".join(sorted(rep_tok_lists[b]))
                rep_sorted_strs[b] = str_b
            if str_a == str_b:
                c_uf.union(a, b)
            else:
                sm = difflib.SequenceMatcher(None, str_a, str_b)
                if (
                    sm.real_quick_ratio() >= CLUSTER_SIM_MIN
                    and sm.quick_ratio() >= CLUSTER_SIM_MIN
                    and sm.ratio() >= CLUSTER_SIM_MIN
                ):
                    c_uf.union(a, b)

    cluster_groups: dict[int, list[int]] = defaultdict(list)
    for idx in range(m):
        cluster_groups[c_uf.find(idx)].append(idx)

    cluster_seq = 0
    clustered_items_count = 0
    sample_clusters: list[dict[str, Any]] = []
    for root in sorted(cluster_groups.keys()):
        members = cluster_groups[root]
        if len(members) < 2:
            continue
        cluster_seq += 1
        cid = f"{slug}_c{cluster_seq:05d}"
        clustered_items_count += len(members)
        for idx in members:
            deduped[idx].local_cluster_id = cid
        if len(sample_clusters) < max_audit_samples:
            sample_clusters.append(
                {
                    "cluster_id": cid,
                    "size": len(members),
                    "nums": [deduped[i].hadith_num for i in members[:5]],
                    "snippets": [deduped[i].matn_original[:110] for i in members[:2]],
                }
            )

    stats = {
        "input_count": n,
        "exact_merged": exact_pairs,
        "near_exact_merged": near_exact_pairs,
        "total_folded": n - len(deduped),
        "output_count": len(deduped),
        "local_clusters_count": cluster_seq,
        "clustered_items_count": clustered_items_count,
    }
    return LocalDedupeResult(
        items=deduped,
        stats=stats,
        sample_merged_pairs=sample_merged,
        sample_clusters=sample_clusters,
    )
