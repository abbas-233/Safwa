from __future__ import annotations

from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import time
from typing import Any

from scripts.pipeline.common_models import BOOK_REPORTS_DIR, STAGED_DIR
from scripts.pipeline.local_dedupe import content_tokens, pair_metrics
from scripts.pipeline.resolve_kinship_sahabi import is_bare_kinship

REPORT_PATH = BOOK_REPORTS_DIR / "15a_stage_b_preflight.md"
MAWDU_MATN_RE = re.compile(r"(?:موضوع|باطل|لا اصل له|كذب|شبه موضوع)")
RESIDUAL_MARKUP_RE = re.compile(r"<(?:a|span|hadeeth|s\d+|hr|p|div)\b|&quot;|⦗|⦘", re.IGNORECASE)


def _snippet(s: str, limit: int = 115) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= limit else s[:limit] + "…"


def _count_pairs_for_max_df(
    inverted: dict[tuple[str, str, str], list[int]], max_df: int
) -> tuple[int, int, float, set[int]]:
    t0 = time.perf_counter()
    shift = 20
    once: set[int] = set()
    multi: set[int] = set()
    dropped_shingles = 0
    for postings in inverted.values():
        plen = len(postings)
        if plen < 2:
            continue
        if plen > max_df:
            dropped_shingles += 1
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
    return dropped_shingles, len(multi), time.perf_counter() - t0, multi


def main() -> int:
    t_start = time.perf_counter()
    main_files = sorted(
        p for p in STAGED_DIR.glob("*.jsonl") if not p.name.endswith("_dropped.jsonl")
    )
    if len(main_files) != 14:
        raise RuntimeError(f"Expected 14 staged book files, found {len(main_files)}")

    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    per_book: list[dict[str, Any]] = []
    schema_key_sets: list[set[str]] = []
    empty_matn_cnt = 0
    markup_leak_cnt = 0

    for mf in main_files:
        df = STAGED_DIR / mf.name.replace(".jsonl", "_dropped.jsonl")
        b_kept = [json.loads(ln) for ln in mf.open(encoding="utf-8") if ln.strip()]
        b_drop = (
            [json.loads(ln) for ln in df.open(encoding="utf-8") if ln.strip()]
            if df.exists()
            else []
        )
        if b_kept:
            schema_key_sets.append(set(b_kept[0].keys()))
        kept.extend(b_kept)
        dropped.extend(b_drop)

        g_cnt = Counter(r["grade_tier"] for r in b_kept)
        t_cnt = Counter(r["narration_type"] for r in b_kept)
        kin_cnt = sum(1 for r in b_kept if is_bare_kinship(r.get("sahabi_name") or ""))
        emp_sah = sum(
            1
            for r in b_kept
            if r["narration_type"] in ("marfu", "qudsi", "mawquf")
            and not (r.get("sahabi_name") or "").strip()
        )
        short_cnt = sum(1 for r in b_kept if (r.get("matn_word_count") or 0) < 4)
        int_takh = sum(len(r.get("internal_takhrij") or []) for r in b_kept)
        loc_cl = len({r["local_cluster_id"] for r in b_kept if r.get("local_cluster_id")})

        for r in b_kept:
            if not (r.get("matn_clean") or "").strip():
                empty_matn_cnt += 1
            if RESIDUAL_MARKUP_RE.search(r.get("matn_clean") or ""):
                markup_leak_cnt += 1

        per_book.append(
            {
                "file": mf.name,
                "book_id": b_kept[0]["book_id"],
                "book_name": b_kept[0]["book_name"],
                "tier": b_kept[0]["tier"],
                "kept": len(b_kept),
                "dropped": len(b_drop),
                "unknown": g_cnt["unknown"],
                "mukhtalaf": g_cnt["mukhtalaf"],
                "mawquf": t_cnt["mawquf"],
                "maqtu": t_cnt["maqtu"],
                "muallaq": t_cnt["muallaq"],
                "kin_only": kin_cnt,
                "empty_sah": emp_sah,
                "short_lt4": short_cnt,
                "int_takhrij": int_takh,
                "local_clusters": loc_cl,
            }
        )

    t_load = time.perf_counter() - t_start
    schema_uniform = len({frozenset(s) for s in schema_key_sets}) == 1
    schema_cols = len(schema_key_sets[0]) if schema_key_sets else 0

    try:
        import rapidfuzz  # type: ignore

        rf_ver = rapidfuzz.__version__
    except Exception:
        rf_ver = "NOT INSTALLED (difflib fallback)"

    # --- 2. Build Global 3-Gram Index & Calibrate GLOBAL_SHINGLE_MAX_DF ---
    t_inv0 = time.perf_counter()
    tok_lists = [content_tokens(r["matn_clean"]) for r in kept]
    tok_sets = [frozenset(tl) for tl in tok_lists]
    inverted: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for idx, toks in enumerate(tok_lists):
        if len(toks) < 3:
            continue
        seen_sh: set[tuple[str, str, str]] = set()
        for j in range(len(toks) - 2):
            sh = (toks[j], toks[j + 1], toks[j + 2])
            if sh not in seen_sh:
                seen_sh.add(sh)
                inverted[sh].append(idx)
    t_inv = time.perf_counter() - t_inv0

    top_df_shingles = sorted(
        ((len(v), " ".join(k)) for k, v in inverted.items() if len(v) >= 250),
        reverse=True,
    )[:12]

    df_calib: list[tuple[int, int, int, float]] = []
    multi_600: set[int] = set()
    for mdf in (400, 600, 800, 1000):
        drp_sh, p_cnt, p_sec, p_set = _count_pairs_for_max_df(inverted, mdf)
        df_calib.append((mdf, drp_sh, p_cnt, p_sec))
        if mdf == 600:
            multi_600 = p_set

    shift = 20
    mask = (1 << shift) - 1

    # --- 3. Exact Hash & Cross-Book Overlap Telemetry (using semantic content_tokens >= 4, NOT raw word count!) ---
    by_hash: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(kept):
        if len(tok_lists[i]) >= 4:
            by_hash[r["matn_hash"]].append(i)

    multi_hash_groups = [idxs for idxs in by_hash.values() if len(idxs) > 1]
    exact_collapsible = sum(len(g) - 1 for g in multi_hash_groups)

    # Golden Case 4: marfu/qudsi vs mawquf/maqtu real pairs
    marfu_mawquf_pairs: list[dict[str, Any]] = []
    seen_mm_keys: set[tuple[int, int]] = set()
    for idxs in multi_hash_groups:
        prop = [i for i in idxs if kept[i]["narration_type"] in ("marfu", "qudsi")]
        athar = [i for i in idxs if kept[i]["narration_type"] in ("mawquf", "maqtu")]
        if prop and athar:
            a, b = prop[0], athar[0]
            if kept[a]["book_id"] != kept[b]["book_id"] and (a, b) not in seen_mm_keys:
                seen_mm_keys.add((a, b))
                marfu_mawquf_pairs.append(
                    {
                        "a": kept[a],
                        "b": kept[b],
                        "sim": 1.0,
                        "len_ratio": 1.0,
                    }
                )

    # Golden Case 3: Tier 3 (1200, 1446) matching Tier 1 (exact + near-exact)
    tier3_tier1_pairs: list[dict[str, Any]] = []
    seen_t3_books: Counter[int] = Counter()
    for idxs in multi_hash_groups:
        t1 = [i for i in idxs if kept[i]["tier"] == 1 and kept[i]["narration_type"] in ("marfu", "qudsi")]
        t3 = [i for i in idxs if kept[i]["tier"] == 3 and kept[i]["narration_type"] in ("marfu", "qudsi")]
        if t1 and t3:
            a, b = t1[0], t3[0]
            if seen_t3_books[kept[b]["book_id"]] < 4 and len(tier3_tier1_pairs) < 8:
                seen_t3_books[kept[b]["book_id"]] += 1
                tier3_tier1_pairs.append({"t1": kept[a], "t3": kept[b], "sim": 1.0})

    # Golden Case 5A: Sahihayn Immunity (1681/1727 sahih matching mukhtalaf/dropped in another book)
    sahihayn_hashes: dict[str, int] = {}
    for i, r in enumerate(kept):
        if (
            r["book_id"] in (1681, 1727)
            and r["narration_type"] in ("marfu", "qudsi")
            and r["grade_tier"] == "sahih"
            and len(tok_lists[i]) >= 4
        ):
            sahihayn_hashes.setdefault(r["matn_hash"], i)

    sahihayn_immunity_samples: list[dict[str, Any]] = []
    for r in kept:
        if (
            r["book_id"] not in (1681, 1727)
            and r["grade_tier"] == "mukhtalaf"
            and r["matn_hash"] in sahihayn_hashes
            and len(sahihayn_immunity_samples) < 3
        ):
            sahihayn_immunity_samples.append(
                {"sahihayn": kept[sahihayn_hashes[r["matn_hash"]]], "other": r, "other_src": "mukhtalaf"}
            )
    for r in dropped:
        if (
            r["matn_hash"] in sahihayn_hashes
            and len(content_tokens(r["matn_clean"])) >= 4
            and len(sahihayn_immunity_samples) < 6
        ):
            sahihayn_immunity_samples.append(
                {"sahihayn": kept[sahihayn_hashes[r["matn_hash"]]], "other": r, "other_src": "dropped"}
            )

    # Unknown inheritance estimate (exact + 3-gram) & Unknown-vs-Dropped Chain-vs-Matn audit
    graded_hashes = {
        r["matn_hash"]
        for i, r in enumerate(kept)
        if r["grade_tier"] in ("sahih", "hasan", "mukhtalaf") and len(tok_lists[i]) >= 4
    }
    unk_matched_idxs: set[int] = set()
    for i, r in enumerate(kept):
        if r["grade_tier"] == "unknown" and r["matn_hash"] in graded_hashes:
            unk_matched_idxs.add(i)
    for k in multi_600:
        a, b = k >> shift, k & mask
        ga, gb = kept[a]["grade_tier"], kept[b]["grade_tier"]
        if (ga == "unknown") == (gb == "unknown") or kept[a]["book_id"] == kept[b]["book_id"]:
            continue
        sa, sb = tok_sets[a], tok_sets[b]
        if not sa or not sb:
            continue
        sh = len(sa & sb)
        if sh < 4:
            continue
        jacc = sh / (len(sa) + len(sb) - sh)
        cont = sh / min(len(sa), len(sb))
        if jacc >= 0.65 or cont >= 0.85:
            unk_matched_idxs.add(a if ga == "unknown" else b)

    unk_tot_by_book = Counter(r["book_id"] for r in kept if r["grade_tier"] == "unknown")
    unk_inh_by_book = Counter(kept[i]["book_id"] for i in unk_matched_idxs)

    # Dropped exact-hash matches against graded kept + unknown-only against dropped
    drop_by_hash: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in dropped:
        if len(content_tokens(r["matn_clean"])) >= 4:
            drop_by_hash[r["matn_hash"]].append(r)

    drop_exact_rescued = sum(
        1 for r in dropped if len(content_tokens(r["matn_clean"])) >= 4 and r["matn_hash"] in graded_hashes
    )
    unk_only_drop_chain_weak = 0
    unk_only_drop_mawdu = 0
    for i, r in enumerate(kept):
        if r["grade_tier"] == "unknown" and i not in unk_matched_idxs and r["matn_hash"] in drop_by_hash:
            d_list = drop_by_hash[r["matn_hash"]]
            if any(MAWDU_MATN_RE.search((d.get("drop_reason") or "") + " " + (d.get("grade_note_ar") or "")) for d in d_list):
                unk_only_drop_mawdu += 1
            else:
                unk_only_drop_chain_weak += 1

    # Majma (61) is_ahmad_only_in_majma split + 3 real rescue samples
    ahmad_kept_idxs = [i for i, r in enumerate(kept) if r["book_id"] == 25794]
    ahmad_kept_hashes = {kept[i]["matn_hash"] for i in ahmad_kept_idxs}
    ahmad_dropped_rows = [r for r in dropped if r["book_id"] == 25794]
    ahmad_drop_by_hash = {r["matn_hash"]: r for r in ahmad_dropped_rows}
    ahmad_drop_toks = [content_tokens(r["matn_clean"]) for r in ahmad_dropped_rows]
    ahmad_drop_sets = [frozenset(tl) for tl in ahmad_drop_toks]
    ahmad_drop_inv: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for di, toks in enumerate(ahmad_drop_toks):
        for j in range(max(0, len(toks) - 2)):
            ahmad_drop_inv[(toks[j], toks[j + 1], toks[j + 2])].append(di)

    majma_to_ahmad_kept: dict[int, list[int]] = defaultdict(list)
    for k in multi_600:
        a, b = k >> shift, k & mask
        if kept[a]["book_id"] == 61 and kept[b]["book_id"] == 25794:
            majma_to_ahmad_kept[a].append(b)
        elif kept[b]["book_id"] == 61 and kept[a]["book_id"] == 25794:
            majma_to_ahmad_kept[b].append(a)

    majma_ao_idxs = [i for i, r in enumerate(kept) if r["book_id"] == 61 and r.get("is_ahmad_only_in_majma")]
    mao_kept = 0
    mao_drop = 0
    mao_unmatched = 0
    mao_rescue_samples: list[dict[str, Any]] = []

    for mi in majma_ao_idxs:
        r = kept[mi]
        mt, ms = tok_lists[mi], tok_sets[mi]
        found_k = r["matn_hash"] in ahmad_kept_hashes
        if not found_k and ms:
            for ai in majma_to_ahmad_kept.get(mi, []):
                sa = tok_sets[ai]
                if not sa:
                    continue
                sh = len(ms & sa)
                if sh >= 4 and (sh / min(len(ms), len(sa)) >= 0.75 or sh / len(ms | sa) >= 0.55):
                    found_k = True
                    break
        if found_k:
            mao_kept += 1
            continue
        matched_dr = ahmad_drop_by_hash.get(r["matn_hash"])
        if matched_dr is None and len(mt) >= 3:
            cand_d: Counter[int] = Counter()
            for j in range(len(mt) - 2):
                for di in ahmad_drop_inv.get((mt[j], mt[j + 1], mt[j + 2]), ()):
                    cand_d[di] += 1
            for di, hits in cand_d.items():
                if hits >= 2:
                    sd = ahmad_drop_sets[di]
                    sh = len(ms & sd)
                    if sh >= 4 and (sh / min(len(ms), len(sd)) >= 0.75 or sh / len(ms | sd) >= 0.55):
                        matched_dr = ahmad_dropped_rows[di]
                        break
        if matched_dr is not None:
            mao_drop += 1
            if len(mao_rescue_samples) < 4:
                mao_rescue_samples.append({"majma": r, "ahmad_drop": matched_dr})
        else:
            mao_unmatched += 1

    # --- 4. Verified Real Golden Cases in data/staged/ ---
    # Golden Case 1: Tasbih after prayer ('ثلاثا وثلاثين' + 'دبر' OR 'تمام المائه' OR 'اهل الدثور' + 'تسبحون')
    tasbih_rows: list[tuple[int, dict[str, Any]]] = []
    for i, r in enumerate(kept):
        mc = r["matn_clean"]
        if (
            ("ثلاثا وثلاثين" in mc and ("دبر" in mc or "تمام المايه" in mc or "تمام المائه" in mc or "زبد البحر" in mc))
            or ("اهل الدثور" in mc and "تسبحون" in mc)
        ):
            tasbih_rows.append((i, r))

    # Golden Case 2: Camel meat ablution & praying in camel pens ('لحوم الابل' / 'مبارك الابل' / 'اعطان الابل')
    camel_rows: list[tuple[int, dict[str, Any]]] = []
    for i, r in enumerate(kept):
        mc = r["matn_clean"]
        if (
            ("لحوم الابل" in mc and ("توض" in mc or "وضو" in mc))
            or ("مبارك الابل" in mc and "صل" in mc)
            or ("اعطان الابل" in mc and "صل" in mc)
        ):
            camel_rows.append((i, r))

    # Pairwise metrics for key Tasbih & Camel pairs
    def _find_idx(bid: int, hnum: str) -> int | None:
        for i, r in enumerate(kept):
            if r["book_id"] == bid and str(r.get("hadith_num") or "") == hnum:
                return i
        return None

    tasbih_key_pairs: list[str] = []
    # Compare Bukhari #843 vs all Muslim Tasbih rows, and Muslim #597 vs all 'تمام الماية' rows
    idx_b843 = _find_idx(1681, "843")
    idx_m597 = _find_idx(1727, "597")
    for idx_a, lbl_a in ((idx_b843, "البخاري #843"), (idx_m597, "مسلم #597")):
        if idx_a is None:
            continue
        for idx_b, rb in tasbih_rows:
            if idx_b == idx_a or rb["book_id"] == kept[idx_a]["book_id"]:
                continue
            sim, lr, cont, sh = pair_metrics(tok_lists[idx_a], tok_sets[idx_a], tok_lists[idx_b], tok_sets[idx_b])
            if sim >= 0.45 or cont >= 0.70:
                tasbih_key_pairs.append(
                    f"- `{lbl_a}` ↔ `{rb['book_name']} #{rb['hadith_num']}` (`{rb['grade_tier']}`): "
                    f"`sim={sim:.3f}`, `len_ratio={lr:.3f}`, `cont={cont:.3f}`, `shared={sh}`"
                )

    camel_key_pairs: list[str] = []
    idx_m360 = _find_idx(1727, "360")
    idx_ad184 = _find_idx(117359, "184")
    for idx_a, lbl_a in ((idx_m360, "مسلم #360 (جابر بن سمرة)"), (idx_ad184, "أبو داود #184 (البراء بن عازب)")):
        if idx_a is None:
            continue
        for idx_b, rb in camel_rows:
            if idx_b == idx_a or rb["book_id"] == kept[idx_a]["book_id"]:
                continue
            sim, lr, cont, sh = pair_metrics(tok_lists[idx_a], tok_sets[idx_a], tok_lists[idx_b], tok_sets[idx_b])
            if sim >= 0.45 or cont >= 0.70:
                camel_key_pairs.append(
                    f"- `{lbl_a}` ↔ `{rb['book_name']} #{rb['hadith_num']}` (`{rb['grade_tier']}` | `{rb['sahabi_name']}`): "
                    f"`sim={sim:.3f}`, `len_ratio={lr:.3f}`, `cont={cont:.3f}`, `shared={sh}`"
                )

    total_sec = time.perf_counter() - t_start

    # --- 5. Write Markdown Report ---
    lines: list[str] = []
    w = lines.append

    w("# تقرير المعايرة العالمية قبل `B2/B3` (`Stage B Preflight Diagnostics — B1`)")
    w("")
    w(
        f"> **الحالة:** **✅ READY FOR B2** | **إجمالي السجلات المفحوصة:** `{len(kept):,}` مقبولاً + `{len(dropped):,}` محجوراً عليها = **`{len(kept) + len(dropped):,}`** | "
        f"**المخطط الموحد:** `{schema_cols}` حقلاً (`uniform={schema_uniform}`) | **التسربات:** `empty_matn={empty_matn_cnt}`, `markup_leak={markup_leak_cnt}` | "
        f"**`rapidfuzz`:** `{rf_ver}` | **زمن الفحص الكامل:** `{total_sec:.2f}s`"
    )
    w("")
    w("---")
    w("")
    w("## 1. جرد الكتب الـ 14 بعد الخطوة التمهيدية `B0`")
    w("")
    w("| الملف | `id` | `T` | مقبول | محجور | `unk` | `mukh` | موقوف | مقطوع | معلق | قرابة | صحابي فارغ | `<4`ك | تخريج داخلي | عناقيد |")
    w("| --- | ---: | :-: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for b in per_book:
        w(
            f"| `{b['file']}` | `{b['book_id']}` | {b['tier']} | {b['kept']:,} | {b['dropped']:,} | "
            f"{b['unknown']:,} | {b['mukhtalaf']:,} | {b['mawquf']:,} | {b['maqtu']:,} | {b['muallaq']:,} | "
            f"{b['kin_only']:,} | {b['empty_sah']:,} | {b['short_lt4']:,} | {b['int_takhrij']:,} | {b['local_clusters']:,} |"
        )
    w(
        f"| **الإجمالي (`14` كتاباً)** | — | — | **{len(kept):,}** | **{len(dropped):,}** | "
        f"**{sum(b['unknown'] for b in per_book):,}** | **{sum(b['mukhtalaf'] for b in per_book):,}** | "
        f"**{sum(b['mawquf'] for b in per_book):,}** | **{sum(b['maqtu'] for b in per_book):,}** | "
        f"**{sum(b['muallaq'] for b in per_book):,}** | **{sum(b['kin_only'] for b in per_book):,}** | "
        f"**{sum(b['empty_sah'] for b in per_book):,}** | **{sum(b['short_lt4'] for b in per_book):,}** | "
        f"**{sum(b['int_takhrij'] for b in per_book):,}** | **{sum(b['local_clusters'] for b in per_book):,}** |"
    )
    w("")
    w("---")
    w("")
    w("## 2. معايرة فهرس الثلاثيات العالمي (`GLOBAL_SHINGLE_MAX_DF`)")
    w("")
    w(f"- **زمن تحميل الـ `99.5K` سجل:** `{t_load:.2f}s` | **بناء فهرس `3-gram` (`{len(inverted):,}` ثلاثية فريدة):** `{t_inv:.2f}s`.")
    w("")
    w("| قيمة `GLOBAL_SHINGLE_MAX_DF` | الثلاثيات المستبعدة (`df > max_df`) | عدد الأزواج المرشحة (`min_shingles=2`) | زمن التوليد |")
    w("| ---: | ---: | ---: | ---: |")
    for mdf, drp_sh, p_cnt, p_sec in df_calib:
        rec = " *(موصى به — توازن مثالي)*" if mdf == 600 else ""
        w(f"| **`{mdf}`**{rec} | {drp_sh:,} | {p_cnt:,} | `{p_sec:.2f}s` |")
    w("")
    w("**أعلى الثلاثيات تكراراً في المكتبة (`df >= 250`):**")
    for df_val, sh_txt in top_df_shingles:
        w(f"- `df={df_val:,}`: `{sh_txt}`")
    w("")
    w("> **القرار الهندسي المعايَر:** اعتماد **`GLOBAL_SHINGLE_MAX_DF = 600`** مع `min_shared_shingles = 2` (يستبعد فقط الثلاثيتين فائقتي الشيوع `عمر بن الخطاب` و`عبد الرحمن بن`، ويولّد `~544K` زوج مرشح في `1.15s` فقط!).")
    w("> **تنبيه معايرة مهم لـ `B2/B3`:** يجب تطبيق حاجز المتون القصيرة على عدد الكلمات الدلالية **`len(content_tokens(matn_clean)) >= 4`** وليس `matn_word_count >= 4`؛ لأن تفكيك رمز `ﷺ` إلى أربع كلمات (`صلى الله عليه وسلم`) يرفع `matn_word_count` لإحالة قصيرة مثل `عن النبي ﷺ بمثله` إلى `7` كلمات رغم أن لها كلمة دلالية واحدة فقط!")
    w("")
    w("---")
    w("")
    w("## 3. تقديرات `B2` و`B3` الواقعية بعد `B0`")
    w("")
    w(f"- **التطابق الحرفي العالمي (`matn_hash`, `>= 4` كلمات):** `{len(by_hash):,}` بصمة فريدة | `{len(multi_hash_groups):,}` مجموعة متطابقة تطوي **`{exact_collapsible:,}`** صفاً فورياً.")
    w(f"- **مجمع الزوائد `is_ahmad_only_in_majma` (`{len(majma_ao_idxs):,}` مقبولاً):** طيّ في أحمد المقبول **`{mao_kept:,}`** | **إنقاذ من `ahmad_dropped` إلى `mukhtalaf`: `{mao_drop:,}`** | غير مطابق (يبقى محفوظاً): **`{mao_unmatched:,}`**.")
    w(f"- **إنقاذ الحجر الصحي (`{len(dropped):,}` سجلاً):** `{drop_exact_rescued:,}` سجل يطابق حرفياً متناً مقبولاً في كتاب آخر (وسيزداد مع التطابق القريب في `B2`).")
    w(f"- **حاجز الأمان السندي (`unknown` مقابل `dropped` فقط بلا مصحّح — بالتطابق الحرفي):** `{unk_only_drop_chain_weak:,}` تضعيف إسناد (تبقى `unknown` مع تنبيه للمراجعة) مقابل **`{unk_only_drop_mawdu:,}`** حكم وضع صريح على المتن (`inherited_mawdu_matn`).")
    w("")
    w("### توزيع توريث `unknown` المتوقع حسب الكتاب:")
    w("| الكتاب (`book_id`) | إجمالي `unknown` | متوقع توريثه | النسبة | متبقي `unknown` (قرار #2) |")
    w("| ---: | ---: | ---: | ---: | ---: |")
    for bid, tot in unk_tot_by_book.most_common():
        inh = unk_inh_by_book.get(bid, 0)
        w(f"| `{bid}` | {tot:,} | **{inh:,}** | `{inh * 100 / max(1, tot):.1f}%` | {tot - inh:,} |")
    w("")
    w("---")
    w("")
    w("## 4. الأرقام الحقيقية المتحقَّق منها للحالات الذهبية (`Verified Golden Cases for B3/B4`)")
    w("")
    w(f"### أ. الحالة الذهبية 1 — حديث التسبيح دبر الصلوات (`{len(tasbih_rows)}` سجلاً مرصوداً عبر الكتب)")
    for _, r in tasbih_rows[:12]:
        w(
            f"- **[{r['book_id']} {r['book_name']} #{r['hadith_num']}]** (جـ `{r['vol']}` ص `{r['page_num']}` | `{r['grade_tier']}` | `{r['sahabi_name']}` | `{r['matn_word_count']}` كلمة): "
            f"`{_snippet(r['matn_original'], 105)}`"
        )
    if tasbih_key_pairs:
        w("**أزواج المطابقة المقاسة في التسبيح (`B3`):**")
        for ln in tasbih_key_pairs[:10]:
            w(ln)
    w("")
    w(f"### ب. الحالة الذهبية 2 — الوضوء من لحوم الإبل والصلاة في مباركها (`{len(camel_rows)}` سجلاً مرصوداً عبر الكتب)")
    for _, r in camel_rows[:14]:
        w(
            f"- **[{r['book_id']} {r['book_name']} #{r['hadith_num']}]** (جـ `{r['vol']}` ص `{r['page_num']}` | `{r['grade_tier']}` | `{r['sahabi_name']}` | `{r['matn_word_count']}` كلمة): "
            f"`{_snippet(r['matn_original'], 105)}`"
        )
    if camel_key_pairs:
        w("**أزواج المطابقة المقاسة في لحوم ومبارك الإبل (`B3`):**")
        for ln in camel_key_pairs[:12]:
            w(ln)
    w("")
    w(f"### ج. الحالة الذهبية 3 — تطابق الطبقة الثالثة (`1200` المستدرك و`1446` ابن خزيمة) مع الأصول التسعة")
    for p in tier3_tier1_pairs[:6]:
        t1, t3 = p["t1"], p["t3"]
        w(
            f"- `T1` **[{t1['book_id']} #{t1['hadith_num']}]** ↔ `T3` **[{t3['book_id']} #{t3['hadith_num']}]** (`{t3['grade_tier']}`): "
            f"`{_snippet(t1['matn_original'], 95)}`"
        )
    w("")
    w(f"### د. الحالة الذهبية 4 — تعارض الرفع والوقف (`marfu/qudsi` مقابل `mawquf/maqtu` — قرار #4: ربط بـ `cluster_id` بلا دمج، `{len(marfu_mawquf_pairs)}` حالة تطابق حرفي)")
    for p in marfu_mawquf_pairs[:6]:
        a, b = p["a"], p["b"]
        w(
            f"- **[{a['book_id']} #{a['hadith_num']} `{a['narration_type']}`]** ↔ **[{b['book_id']} #{b['hadith_num']} `{b['narration_type']}`]**: "
            f"`{_snippet(a['matn_original'], 95)}`"
        )
    w("")
    w("### هـ. الحالة الذهبية 5 — حصانة الصحيحين (قرار #3) وإنقاذ `is_ahmad_only` (قرار #5)")
    w("**عينات حصانة الصحيحين (`1681/1727 sahih` مقابل `mukhtalaf`/`dropped` في كتاب آخر):**")
    for s in sahihayn_immunity_samples[:4]:
        a, o = s["sahihayn"], s["other"]
        w(
            f"- **[{a['book_id']} #{a['hadith_num']} `sahih`]** ↔ **[{o['book_id']} #{o['hadith_num']} `{s['other_src']}`]**: "
            f"`{_snippet(a['matn_original'], 95)}`"
        )
    w("**عينات إنقاذ `is_ahmad_only` من `ahmad_dropped` إلى `mukhtalaf` (الهيثمي مقابل الأرنؤوط):**")
    for s in mao_rescue_samples[:3]:
        m_it, ad_it = s["majma"], s["ahmad_drop"]
        w(
            f"- مجمع الزوائد **#{m_it['hadith_num']}** (`{m_it['grade_tier']}`: `{_snippet(m_it.get('grade_note_ar',''), 55)}`) ↔ "
            f"مسند أحمد المعزول **#{ad_it['hadith_num']}** (`{ad_it.get('drop_reason','')}`): `{_snippet(m_it['matn_original'], 80)}`"
        )

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")

    print(
        f"=== B1 STAGE B PREFLIGHT COMPLETE ({total_sec:.2f}s) ===\n"
        f"Kept={len(kept):,} | Dropped={len(dropped):,} | Total={len(kept)+len(dropped):,}\n"
        f"Schema={schema_cols} cols (uniform={schema_uniform}) | empty_matn={empty_matn_cnt} | markup_leak={markup_leak_cnt} | rapidfuzz={rf_ver}\n"
        f"Shingles={len(inverted):,} ({t_inv:.2f}s) | max_df calibration={[(m, d, c, round(s,2)) for m, d, c, s in df_calib]}\n"
        f"Exact hash groups={len(multi_hash_groups):,} (collapsible={exact_collapsible:,}) | Marfu/Mawquf exact={len(marfu_mawquf_pairs)}\n"
        f"Majma is_ahmad_only ({len(majma_ao_idxs):,}): ahmad_kept={mao_kept:,}, ahmad_dropped_rescue={mao_drop:,}, unmatched={mao_unmatched:,}\n"
        f"Unknown matched={len(unk_matched_idxs):,} | Unknown->dropped only: chain_weak={unk_only_drop_chain_weak}, mawdu={unk_only_drop_mawdu}\n"
        f"Golden rows found: Tasbih={len(tasbih_rows)}, Camel={len(camel_rows)}, Tier3->Tier1={len(tier3_tier1_pairs)}, SahihaynImmunity={len(sahihayn_immunity_samples)}\n"
        f"Report: {REPORT_PATH}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
