from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import random
import re
import sys
import time
from typing import Any
import urllib.error
import urllib.request

from scripts.pipeline.common_models import MANIFEST_PATH, RAW_DIR, load_manifest

HTML_TAG_RE = re.compile(r"<([a-zA-Z0-9]+)(?:\s+class=[\"']([^\"']+)[\"'])?")
FOOTNOTE_SEP_RE = re.compile(r"(?:_{5,}|─{5,}|-{5,}|<span\s+class=[\"']footnote)")
ARABIC_NUM_LINE_RE = re.compile(r"(?:^|\n)\s*[\[\(]?[0-9٠-٩]+[\]\)]?\s*[-–ـ\.\:]")


def _is_valid_json_file(path: Path, min_bytes: int = 256) -> bool:
    if not path.exists() or path.stat().st_size < min_bytes:
        return False
    try:
        json.loads(path.read_text(encoding="utf-8"))
        return True
    except Exception:
        return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def download_json_atomic(
    url: str,
    dest_path: Path,
    headers: dict[str, str],
    *,
    max_retries: int = 5,
    timeout_sec: int = 120,
    force: bool = False,
) -> dict[str, Any]:
    """Download JSON from url into dest_path atomically with 429/5xx backoff and resume."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if not force and _is_valid_json_file(dest_path):
        return {
            "url": url,
            "path": str(dest_path),
            "status": "skipped_cached",
            "bytes": dest_path.stat().st_size,
            "sha256": _sha256_file(dest_path),
            "error": None,
        }

    req_headers = dict(headers)
    req_headers.setdefault("Accept-Encoding", "gzip")
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".tmp")

    delay = 1.0
    last_error = ""
    for attempt in range(max_retries + 1):
        try:
            req = urllib.request.Request(url, headers=req_headers, method="GET")
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                raw_bytes = resp.read()
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    raw_bytes = gzip.decompress(raw_bytes)

            # Validate UTF-8 JSON before committing atomically
            text = raw_bytes.decode("utf-8")
            json.loads(text)

            tmp_path.write_bytes(raw_bytes)
            sha = _sha256_file(tmp_path)
            os.replace(tmp_path, dest_path)
            return {
                "url": url,
                "path": str(dest_path),
                "status": "downloaded",
                "bytes": len(raw_bytes),
                "sha256": sha,
                "error": None,
            }
        except urllib.error.HTTPError as e:
            last_error = f"HTTP {e.code}: {e.reason}"
            # Do not burn retries on 403/404 (e.g. sandbox proxy or missing book)
            if e.code in (400, 401, 403, 404):
                break
            if e.code == 429 or e.code >= 500:
                if attempt == max_retries:
                    break
                retry_after = e.headers.get("Retry-After") if e.headers else None
                wait = float(retry_after) if retry_after and retry_after.isdigit() else delay
                time.sleep(wait + random.uniform(0.15, 0.5))
                delay = min(delay * 2.0, 20.0)
                continue
            break
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
            last_error = f"{type(e).__name__}: {e}"
            # Fail fast on DNS ENOTFOUND / getaddrinfo inside sandbox
            if "getaddrinfo" in last_error or "Name or service not known" in last_error:
                break
            if attempt == max_retries:
                break
            time.sleep(delay + random.uniform(0.15, 0.5))
            delay = min(delay * 2.0, 20.0)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    return {
        "url": url,
        "path": str(dest_path),
        "status": "failed",
        "bytes": 0,
        "sha256": "",
        "error": last_error,
    }


def _summarize_book_file(book_cfg: dict[str, Any], book_path: Path, meta_path: Path | None = None) -> dict[str, Any]:
    data = json.loads(book_path.read_text(encoding="utf-8"))
    pages = data.get("pages") or []
    indexes = data.get("indexes") or {}
    gen = data.get("indexes_generated") or {}
    if meta_path and meta_path.exists():
        meta_data = json.loads(meta_path.read_text(encoding="utf-8"))
        meta_idx = meta_data.get("indexes") or {}
        if meta_idx:
            indexes = meta_idx
    numbers = indexes.get("numbers") or indexes.get("hadiths") or {}
    return {
        "book_id": book_cfg["turath_id"],
        "slug": book_cfg["slug"],
        "name_ar": book_cfg["name_ar"],
        "tier": book_cfg["tier"],
        "pages_count": len(pages),
        "hadith_index_count": len(numbers),
        "hadith_max": indexes.get("number_max") or gen.get("hadith_max"),
        "headings_count": len(indexes.get("headings") or []),
        "volumes_count": len(indexes.get("volumes") or []),
    }


def download_all_books(
    manifest_path: Path = MANIFEST_PATH,
    raw_dir: Path = RAW_DIR,
    *,
    only_ids: list[int] | None = None,
    max_workers: int = 3,
    force: bool = False,
) -> dict[str, Any]:
    """Download all 14 locked books + metadata JSONs and write data/raw/download_report.json."""
    manifest = load_manifest(manifest_path)
    src = manifest["primary_source"]
    headers = dict(src["required_headers"])
    book_tmpl: str = src["book_file_template"]
    meta_tmpl: str = src["meta_api_template"]

    books = manifest["books"]
    if only_ids:
        id_set = set(only_ids)
        books = [b for b in books if b["turath_id"] in id_set]

    raw_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    def worker(book_cfg: dict[str, Any]) -> dict[str, Any]:
        bid = book_cfg["turath_id"]
        time.sleep(random.uniform(0.25, 0.55))
        book_path = raw_dir / f"{bid}.json"
        meta_path = raw_dir / f"{bid}.meta.json"

        book_res = download_json_atomic(
            book_tmpl.format(book_id=bid), book_path, headers, force=force
        )
        meta_res = download_json_atomic(
            meta_tmpl.format(book_id=bid), meta_path, headers, force=force
        )

        entry: dict[str, Any] = {
            "book_id": bid,
            "slug": book_cfg["slug"],
            "name_ar": book_cfg["name_ar"],
            "tier": book_cfg["tier"],
            "status": book_res["status"],
            "meta_status": meta_res["status"],
            "file_bytes": book_res["bytes"],
            "sha256": book_res["sha256"],
            "error": book_res["error"] or meta_res["error"],
        }
        if book_res["status"] in ("downloaded", "skipped_cached"):
            entry.update(_summarize_book_file(book_cfg, book_path, meta_path))
        return entry

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(worker, b): b for b in books}
        for fut in as_completed(futures):
            res = fut.result()
            results.append(res)
            status_tag = res["status"].upper()
            size_mb = res["file_bytes"] / (1024 * 1024)
            print(
                f"[{status_tag}] {res['book_id']} ({res['slug']}) | "
                f"{size_mb:.2f} MB | pages={res.get('pages_count', 0)} | "
                f"hadith_idx={res.get('hadith_index_count', 0)} | err={res['error']}",
                flush=True,
            )

    order_map = {b["turath_id"]: b["rank"] for b in manifest["books"]}
    results.sort(key=lambda r: order_map.get(r["book_id"], 999))

    succeeded = sum(1 for r in results if r["status"] in ("downloaded", "skipped_cached"))
    failed = len(results) - succeeded
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_books": len(results),
        "succeeded": succeeded,
        "failed": failed,
        "total_bytes": sum(r["file_bytes"] for r in results),
        "total_mb": round(sum(r["file_bytes"] for r in results) / (1024 * 1024), 2),
        "books": results,
    }
    (raw_dir / "download_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def generate_calibration_preview(
    manifest_path: Path = MANIFEST_PATH,
    raw_dir: Path = RAW_DIR,
) -> dict[str, Any]:
    """Inspect 5 representative pages per book and write _calibration_stats.json & _samples_preview.md."""
    manifest = load_manifest(manifest_path)
    cal_stats: list[dict[str, Any]] = []
    md_lines: list[str] = [
        "# معاينة عينات الكتب الـ 14 (Calibration Samples for Phase 2)",
        "",
    ]

    for b in manifest["books"]:
        bid = b["turath_id"]
        path = raw_dir / f"{bid}.json"
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        pages = data.get("pages") or []
        n = len(pages)
        if n == 0:
            continue

        # Scan tag & footnote stats across up to 300 evenly sampled pages
        step = max(1, n // 300)
        tag_counts: Counter[str] = Counter()
        footnote_sep_pages = 0
        numbered_pages = 0
        longest_fn_idx = 0
        longest_fn_len = -1

        for idx in range(0, n, step):
            txt = pages[idx].get("text") or ""
            for tag, cls in HTML_TAG_RE.findall(txt):
                key = f"<{tag}.{cls}>" if cls else f"<{tag}>"
                tag_counts[key] += 1
            m_sep = FOOTNOTE_SEP_RE.search(txt)
            if m_sep:
                footnote_sep_pages += 1
                tail_len = len(txt) - m_sep.start()
                if tail_len > longest_fn_len:
                    longest_fn_len = tail_len
                    longest_fn_idx = idx
            if ARABIC_NUM_LINE_RE.search(txt):
                numbered_pages += 1

        # Select 5 sample indices
        hadiths_map = (data.get("indexes") or {}).get("hadiths") or {}
        first_h_page = None
        if hadiths_map:
            try:
                first_h_page = max(0, min(int(v) - 1 for v in hadiths_map.values() if isinstance(v, int)))
            except Exception:
                first_h_page = None
        sample_indices = sorted(
            {
                first_h_page if (first_h_page is not None and first_h_page < n) else min(5, n - 1),
                min(int(n * 0.25), n - 1),
                min(int(n * 0.50), n - 1),
                longest_fn_idx,
                min(int(n * 0.90), n - 1),
            }
        )

        sampled_n = len(range(0, n, step))
        cal_stats.append(
            {
                "book_id": bid,
                "slug": b["slug"],
                "name_ar": b["name_ar"],
                "pages_count": n,
                "hadith_index_count": len(hadiths_map),
                "hadith_max": (data.get("indexes_generated") or {}).get("hadith_max"),
                "top_html_tags": tag_counts.most_common(8),
                "footnote_sep_ratio": round(footnote_sep_pages / max(1, sampled_n), 3),
                "numbered_line_ratio": round(numbered_pages / max(1, sampled_n), 3),
                "sample_indices": sample_indices,
            }
        )

        md_lines.append(f"## {b['rank']}. {b['name_ar']} (`{bid}` — `{b['slug']}`)")
        md_lines.append(
            f"- **الصفحات:** {n:,} | **فهرس الأحاديث:** {len(hadiths_map):,} | "
            f"**أوسمة HTML:** `{dict(tag_counts.most_common(6))}`"
        )
        for sidx in sample_indices[:3]:
            pg = pages[sidx]
            snippet = (pg.get("text") or "")[:900].replace("\r\n", "\n")
            md_lines.append(f"### عينة صفحة `idx={sidx}` (جـ `{pg.get('vol')}` / ص `{pg.get('page')}`)")
            md_lines.append("```text")
            md_lines.append(snippet)
            md_lines.append("```")
        md_lines.append("")

    out_stats = {"books_calibrated": len(cal_stats), "stats": cal_stats}
    (raw_dir / "_calibration_stats.json").write_text(
        json.dumps(out_stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (raw_dir / "_samples_preview.md").write_text("\n".join(md_lines), encoding="utf-8")
    return out_stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download the 14 locked Sunnah books from turath.io.")
    parser.add_argument("--only", type=str, default="", help="Comma-separated book IDs to download only.")
    parser.add_argument("--workers", type=int, default=3, help="Concurrent downloads (default: 3).")
    parser.add_argument("--force", action="store_true", help="Re-download even if cached.")
    parser.add_argument("--calibrate", action="store_true", help="Generate sample calibration report after download.")
    args = parser.parse_args(argv)

    only_ids = [int(x.strip()) for x in args.only.split(",") if x.strip()] if args.only else None
    report = download_all_books(only_ids=only_ids, max_workers=args.workers, force=args.force)
    print(
        f"\nSUMMARY: {report['succeeded']}/{report['total_books']} succeeded | "
        f"failed={report['failed']} | total={report['total_mb']} MB",
        flush=True,
    )
    if args.calibrate and report["succeeded"] > 0:
        cal = generate_calibration_preview()
        print(f"CALIBRATION: generated stats & preview for {cal['books_calibrated']} books.", flush=True)
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
