from __future__ import annotations

import argparse
from collections import Counter
import importlib
import json
from pathlib import Path
import random
import re
from typing import Any

from scripts.pipeline.base_parser import BaseBookParser
from scripts.pipeline.common_arabic import ISNAD_LEAK_RE
from scripts.pipeline.common_models import (
    BOOK_REPORTS_DIR,
    STAGED_DIR,
    RawExtractedItem,
    get_book_manifest_entry,
    load_manifest,
)
from scripts.pipeline.local_dedupe import LocalDedupeResult, deduplicate_within_book

# Explicit parser registry (also auto-discovers scripts/pipeline/parsers/p_{book_id}_{slug}.py)
PARSER_REGISTRY: dict[int, type[BaseBookParser]] = {}

RESIDUAL_MARKUP_RE = re.compile(r"<(?:a|span|hadeeth|s\d+|hr|p|div)\b|&quot;|⦗|⦘", re.IGNORECASE)

# Books whose raw edition does not contain inline editor grades (graded via cross-book inheritance in Stage B)
UNGRADED_BOOK_IDS: frozenset[int] = frozenset({829, 22804})
# Books whose connected narrations are graded sahih by edition policy, while disconnected
# balaghat/mursal/athar remain 'unknown' intentionally for Stage B cross-book inheritance (Muwatta Malik 1699)
PARTIAL_INHERITANCE_BOOK_IDS: frozenset[int] = frozenset({1699})
# Books where explicit verdicts & editor critiques are graded strictly (~70%), while genuinely silent
# unrevised entries ('سكت عنه الحاكم') honestly remain 'unknown' for Stage B cross-book inheritance (Mustadrak 1200)
SILENT_PARTIAL_INHERITANCE_BOOK_IDS: frozenset[int] = frozenset({1200})


def register_parser(cls: type[BaseBookParser]) -> type[BaseBookParser]:
    """Class decorator to register a concrete BaseBookParser."""
    PARSER_REGISTRY[int(cls.book_id)] = cls
    return cls


def load_parser_class(book_id: int) -> type[BaseBookParser]:
    """Resolve a book's parser from PARSER_REGISTRY or auto-import p_{book_id}_{slug}.py."""
    if book_id in PARSER_REGISTRY:
        return PARSER_REGISTRY[book_id]
    entry = get_book_manifest_entry(book_id)
    slug = entry["slug"]
    module_name = f"scripts.pipeline.parsers.p_{book_id}_{slug}"
    try:
        mod = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError(
            f"No parser implemented yet for book {book_id} ({slug}). "
            f"Expected module '{module_name}'."
        ) from exc

    if book_id in PARSER_REGISTRY:
        return PARSER_REGISTRY[book_id]
    for obj in vars(mod).values():
        if (
            isinstance(obj, type)
            and issubclass(obj, BaseBookParser)
            and obj is not BaseBookParser
            and getattr(obj, "book_id", None) == book_id
        ):
            PARSER_REGISTRY[book_id] = obj
            return obj
    raise RuntimeError(f"Module '{module_name}' does not define a BaseBookParser for book_id={book_id}")


def evaluate_book_gates(
    *,
    book_id: int,
    expected_count: int | None,
    raw_extracted_count: int,
    accepted_items: list[RawExtractedItem],
    dropped_items: list[RawExtractedItem],
    dedupe_result: LocalDedupeResult,
    pre_folded_count: int = 0,
) -> tuple[bool, list[dict[str, Any]]]:
    """Evaluate the 6 Per-Book Sign-Off Gates (Stage A - 2C)."""
    all_checked = accepted_items + dropped_items
    total_checked = len(all_checked)
    gates: list[dict[str, Any]] = []

    # Gate 1: Coverage (±3% of expected printed hadith count when known; includes pre-folded ref-only chains)
    total_accounted = raw_extracted_count + pre_folded_count
    if expected_count and expected_count > 0:
        ratio = total_accounted / expected_count
        g1_pass = 0.97 <= ratio <= 1.15  # Allow slight surplus for muallaqat/athar; forbid missing >3%
        if pre_folded_count > 0:
            g1_detail = (
                f"{total_accounted:,} extracted ({raw_extracted_count:,} standalone + "
                f"{pre_folded_count:,} ref-folded) vs {expected_count:,} expected ({ratio:.1%})"
            )
        else:
            g1_detail = f"{raw_extracted_count:,} extracted vs {expected_count:,} expected ({ratio:.1%})"
    else:
        g1_pass = total_accounted > 0
        g1_detail = f"{total_accounted:,} extracted (no meta number_max)"
    gates.append({"id": 1, "name": "Coverage", "passed": g1_pass, "detail": g1_detail})

    # Gate 2: Zero Markup Leak
    markup_leaks = sum(
        1
        for it in dedupe_result.items
        if RESIDUAL_MARKUP_RE.search(it.matn_original) or RESIDUAL_MARKUP_RE.search(it.matn_clean)
    )
    gates.append(
        {
            "id": 2,
            "name": "Zero Markup Leak",
            "passed": markup_leaks == 0,
            "detail": f"{markup_leaks} items with residual HTML/entity/page markers",
        }
    )

    # Gate 3: Isnad & Sahabi Extraction (>= 95% sahabi on marfu/qudsi/mawquf; < 1% leaked isnad prefix)
    musnad_items = [
        it for it in dedupe_result.items if it.narration_type in {"marfu", "qudsi", "mawquf"}
    ]
    sahabi_ok = sum(1 for it in musnad_items if bool(it.sahabi_name.strip()))
    sahabi_rate = (sahabi_ok / len(musnad_items)) if musnad_items else 1.0
    isnad_leaks = sum(
        1 for it in dedupe_result.items if ISNAD_LEAK_RE.search(it.matn_clean[:80])
    )
    isnad_leak_rate = (isnad_leaks / len(dedupe_result.items)) if dedupe_result.items else 0.0
    g3_pass = sahabi_rate >= 0.95 and isnad_leak_rate < 0.01
    gates.append(
        {
            "id": 3,
            "name": "Isnad & Sahabi",
            "passed": g3_pass,
            "detail": (
                f"sahabi={sahabi_rate:.1%} ({sahabi_ok:,}/{len(musnad_items):,}), "
                f"isnad_leak={isnad_leak_rate:.2%} ({isnad_leaks})"
            ),
        }
    )

    # Gate 4: Grading Coverage (>= 95% non-unknown for graded editions)
    graded_count = sum(1 for it in all_checked if it.grade_tier != "unknown")
    grade_rate = (graded_count / total_checked) if total_checked else 0.0
    if book_id in UNGRADED_BOOK_IDS:
        g4_pass = True
        g4_detail = f"{grade_rate:.1%} inline graded (ungraded edition -> inherits in Stage B)"
    elif book_id in PARTIAL_INHERITANCE_BOOK_IDS:
        core_prophetic = [it for it in all_checked if it.narration_type in {"marfu", "qudsi"}]
        core_graded = sum(1 for it in core_prophetic if it.grade_tier != "unknown")
        core_rate = (core_graded / len(core_prophetic)) if core_prophetic else 1.0
        g4_pass = core_rate == 1.0 and grade_rate >= 0.70
        g4_detail = (
            f"{grade_rate:.1%} graded ({graded_count:,}/{total_checked:,}); "
            f"connected marfu/qudsi={core_rate:.1%} ({core_graded:,}/{len(core_prophetic):,}), "
            f"balaghat/mursal inherit in Stage B"
        )
    elif book_id in SILENT_PARTIAL_INHERITANCE_BOOK_IDS:
        g4_pass = grade_rate >= 0.65
        g4_detail = (
            f"{grade_rate:.1%} explicitly graded/critiqued ({graded_count:,}/{total_checked:,}); "
            f"silent Hakim entries inherit in Stage B"
        )
    else:
        g4_pass = grade_rate >= 0.95
        g4_detail = f"{grade_rate:.1%} graded ({graded_count:,}/{total_checked:,})"
    gates.append({"id": 4, "name": "Grading Coverage", "passed": g4_pass, "detail": g4_detail})

    # Gate 5: Intra-Book Dedupe Sanity (informational pass if non-empty & zero empty matns)
    empty_matns = sum(1 for it in dedupe_result.items if it.matn_word_count < 2)
    g5_pass = empty_matns == 0
    st = dedupe_result.stats
    g5_detail = (
        f"folded={st['total_folded']:,} (exact={st['exact_merged']:,}, near={st['near_exact_merged']:,}), "
        f"clusters={st['local_clusters_count']:,}, empty_matns={empty_matns}"
    )
    gates.append({"id": 5, "name": "Intra-Book Dedupe", "passed": g5_pass, "detail": g5_detail})

    # Gate 6: Narration Type Sanity
    type_counts = Counter(it.narration_type for it in dedupe_result.items)
    g6_pass = len(dedupe_result.items) > 0
    g6_detail = ", ".join(f"{k}={v:,}" for k, v in type_counts.most_common())
    gates.append({"id": 6, "name": "Narration Types", "passed": g6_pass, "detail": g6_detail})

    overall = all(g["passed"] for g in gates)
    return overall, gates


def write_jsonl(path: Path, items: list[RawExtractedItem]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps(it.to_dict(), ensure_ascii=False) + "\n")


def render_book_report(
    *,
    entry: dict[str, Any],
    overall_pass: bool,
    gates: list[dict[str, Any]],
    raw_count: int,
    accepted_items: list[RawExtractedItem],
    dropped_items: list[RawExtractedItem],
    dedupe_result: LocalDedupeResult,
    seed: int = 42,
) -> str:
    """Render a compact Markdown audit report with Scorecard + 30 audit samples."""
    rng = random.Random(seed)
    verdict = "✅ CERTIFIED" if overall_pass else "⚠️ NEEDS TUNING"
    grade_counts = Counter(it.grade_tier for it in (accepted_items + dropped_items))
    type_counts = Counter(it.narration_type for it in dedupe_result.items)

    lines: list[str] = [
        f"# تقرير اعتماد الكتاب `{entry['rank']:02d}` — {entry['name_ar']} (`{entry['turath_id']}`)",
        "",
        f"> **الحالة النهائية:** **{verdict}** | **المستخرج الخام:** `{raw_count:,}` | "
        f"**المقبول بعد الدمج الداخلي:** `{len(dedupe_result.items):,}` | "
        f"**المعزول في الحجر الصحي (`dropped`):** `{len(dropped_items):,}`",
        "",
        "## 1. بطاقة درجات بوابات الاعتماد الـ 6 (`Sign-Off Scorecard`)",
        "",
        "| # | البوابة | الحالة | التفاصيل |",
        "| ---: | --- | :---: | --- |",
    ]
    for g in gates:
        icon = "✅" if g["passed"] else "❌"
        lines.append(f"| {g['id']} | **{g['name']}** | {icon} | {g['detail']} |")

    lines.extend(
        [
            "",
            "## 2. توزيع الأحكام وأنواع النصوص",
            "",
            "- **الأحكام (`grade_tier` قبل الدمج):** "
            + ", ".join(f"`{k}`: **{v:,}**" for k, v in grade_counts.most_common()),
            "- **أنواع النصوص (`narration_type` بعد الدمج):** "
            + ", ".join(f"`{k}`: **{v:,}**" for k, v in type_counts.most_common()),
            "",
            "## 3. عينات التدقيق العشوائية (10 مقبولة + 10 معزولة + 10 مدمجة/حدّية)",
            "",
            "### أ. 10 عينات عشوائية مقبولة (`Accepted`)",
        ]
    )
    accepted_sample = rng.sample(dedupe_result.items, min(10, len(dedupe_result.items)))
    for i, it in enumerate(accepted_sample, 1):
        lines.append(
            f"{i}. **رقم `{it.hadith_num}`** (جـ `{it.vol}` / ص `{it.page_num}` | `{it.narration_type}` | `{it.grade_tier}` | "
            f"الصحابي: `{it.sahabi_name or '—'}` | داخلي: `{len(it.internal_takhrij)}`)\n"
            f"   - {it.matn_original[:180]}"
        )

    lines.append("")
    lines.append("### ب. 10 عينات عشوائية معزولة في الحجر الصحي (`Dropped — daif_consensus`)")
    if not dropped_items:
        lines.append("- *لا توجد أحاديث معزولة في هذا الكتاب.*")
    else:
        dropped_sample = rng.sample(dropped_items, min(10, len(dropped_items)))
        for i, it in enumerate(dropped_sample, 1):
            lines.append(
                f"{i}. **رقم `{it.hadith_num}`** (سبب العزل: `{it.drop_reason}` | الحكم: `{it.grade_note_ar[:100]}`)\n"
                f"   - المتن: {it.matn_original[:150]}"
            )

    lines.append("")
    lines.append("### ج. عينات الدمج الداخلي والحالات الحدّية (`Merged Pairs & Edge Cases`)")
    if dedupe_result.sample_merged_pairs:
        for i, p in enumerate(dedupe_result.sample_merged_pairs[:6], 1):
            lines.append(
                f"{i}. **[دمج `{p['reason']}` | sim=`{p['similarity']}` | len=`{p['length_ratio']}`]** "
                f"`#{p['a_num']}` ⇄ `#{p['b_num']}`\n"
                f"   - أ: {p['a_snippet']}\n"
                f"   - ب: {p['b_snippet']}"
            )
    else:
        lines.append("- *لا توجد أزواج مدمجة داخلياً.*")

    edge_items = [
        it
        for it in dedupe_result.items
        if (not it.sahabi_name.strip() and it.narration_type in {"marfu", "qudsi"})
        or ISNAD_LEAK_RE.search(it.matn_clean[:80])
    ]
    if edge_items:
        lines.append("")
        lines.append("#### عينات حالات حدّية (صحابي فارغ أو اشتباه إسناد):")
        for i, it in enumerate(edge_items[:4], 1):
            lines.append(
                f"{i}. **رقم `{it.hadith_num}`** (`{it.narration_type}` | الصحابي: `{it.sahabi_name or 'فارغ'}`): "
                f"{it.matn_original[:160]}"
            )

    return "\n".join(lines) + "\n"


def run_book_gate(book_id: int, *, dry_run: bool = False) -> tuple[bool, Path | None]:
    """Execute Stage A (2B + 2C) for a single book and write staged JSONL + report."""
    entry = get_book_manifest_entry(book_id)
    parser_cls = load_parser_class(book_id)
    parser = parser_cls(book_entry=entry)

    raw_items = parser.parse()
    pre_folded_count = sum(len(it.internal_takhrij) for it in raw_items)
    accepted = [it for it in raw_items if it.grade_tier != "daif_consensus"]
    dropped = [it for it in raw_items if it.grade_tier == "daif_consensus"]

    dedupe_result = deduplicate_within_book(accepted, slug=parser.slug)
    overall_pass, gates = evaluate_book_gates(
        book_id=book_id,
        expected_count=parser.expected_hadith_count,
        raw_extracted_count=len(raw_items),
        accepted_items=accepted,
        dropped_items=dropped,
        dedupe_result=dedupe_result,
        pre_folded_count=pre_folded_count,
    )

    prefix = f"{parser.rank:02d}_{parser.book_id}_{parser.slug}"
    report_path: Path | None = None
    if not dry_run:
        write_jsonl(STAGED_DIR / f"{prefix}.jsonl", dedupe_result.items)
        write_jsonl(STAGED_DIR / f"{prefix}_dropped.jsonl", dropped)
        BOOK_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        report_path = BOOK_REPORTS_DIR / f"{prefix}_report.md"
        report_md = render_book_report(
            entry=entry,
            overall_pass=overall_pass,
            gates=gates,
            raw_count=len(raw_items),
            accepted_items=accepted,
            dropped_items=dropped,
            dedupe_result=dedupe_result,
        )
        report_path.write_text(report_md, encoding="utf-8")

    verdict = "CERTIFIED" if overall_pass else "NEEDS_TUNING"
    print(f"[{verdict}] Book {prefix} — {entry['name_ar']}")
    print(
        f"  raw={len(raw_items):,} | accepted_after_dedupe={len(dedupe_result.items):,} | "
        f"dropped={len(dropped):,} | clusters={dedupe_result.stats['local_clusters_count']:,}"
    )
    for g in gates:
        mark = "PASS" if g["passed"] else "FAIL"
        print(f"  Gate {g['id']} [{mark}] {g['name']}: {g['detail']}")
    if report_path:
        print(f"  Report: {report_path}")
    return overall_pass, report_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Stage A per-book parser runner & sign-off gate.")
    ap.add_argument("--book", type=int, help="turath_id of the book to run (e.g. 1681)")
    ap.add_argument("--list", action="store_true", help="List all 14 books and parser availability")
    ap.add_argument("--dry-run", action="store_true", help="Run gates without writing staged files")
    args = ap.parse_args(argv)

    if args.list:
        for b in load_manifest()["books"]:
            bid = int(b["turath_id"])
            slug = b["slug"]
            pfile = Path(__file__).parent / "parsers" / f"p_{bid}_{slug}.py"
            status = "READY" if pfile.exists() else "PENDING"
            print(f"{b['rank']:02d} | {bid:>6} | {slug:<15} | {status:<7} | {b['name_ar']}")
        return 0

    if not args.book:
        ap.error("Provide --book <turath_id> or --list")

    passed, _ = run_book_gate(args.book, dry_run=args.dry_run)
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
