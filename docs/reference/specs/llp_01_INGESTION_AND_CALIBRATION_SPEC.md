# المواصفة 01: التحميل المحمي للكتب الـ 14 المعتمدة (`Phase 1 Spec`)

> **المدخلات:** [`01_CORPUS_MANIFEST.json`](../01_CORPUS_MANIFEST.json) (الكتب الـ 14 المحسومة والمعتمدة رسمياً)  
> **المخرج البرمجي:** `scripts/pipeline/download_books.py` (مكتبات بايثون القياسية فقط عبر `py`).  
> **ملاحظة:** تم حذف أي خطوات مقارنة إضافية للنسخ بعد حسمك النهائي لجميع الكتب الـ 14 (بما فيها سنن النسائي `829` والمطالب العالية `22804` والمستدرك `1200` والترمذي `1363` والموطأ `1699`).

---

## 1. تصميم سكربت التحميل (`scripts/pipeline/download_books.py`)

### أ. التوازي المحمي ومعالج `Rate Limit` والاستئناف (`Resume`)
- يستخدم `concurrent.futures.ThreadPoolExecutor(max_workers=3)` و`urllib.request` المدمج في Python 3.13.
- يرسل الترويسة القياسية `User-Agent` (اللازمة فقط لتمرير الطلب عبر Cloudflare عند `files.turath.io` دون خطأ `403`).
- يعالج أخطاء `429` و`5xx` بـ Exponential Backoff (`1s -> 2s -> 4s -> 8s -> 16s`) مع احترام `Retry-After`، وفاصل مهذب `0.4s` بين الطلبات.
- **الكتابة الذرّية والاستئناف:** يكتب أولاً في `data/raw/{book_id}.json.tmp`، يتحقق من صلاحية JSON، ثم يعيد تسميته إلى `data/raw/{book_id}.json`. عند إعادة التشغيل يتخطى تلقائياً أي كتاب مكتمل.

### ب. توقيع الدوال الرئيسية
```python
from __future__ import annotations

from pathlib import Path
from typing import Any


def download_single_book(
    book_id: int,
    url: str,
    dest_path: Path,
    headers: dict[str, str],
    max_retries: int = 5,
    force: bool = False,
) -> dict[str, Any]:
    """Download one turath.io book JSON atomically with 429/5xx backoff and resume support."""
    raise NotImplementedError


def download_all_books(
    manifest_path: Path,
    raw_dir: Path,
    only_ids: list[int] | None = None,
    max_workers: int = 3,
    force: bool = False,
) -> dict[str, Any]:
    """Download all 14 locked books to data/raw/ and write data/raw/download_report.json."""
    raise NotImplementedError
```

### ج. معايرة سريعة للعينات (مدمجة كخيار `--calibrate`)
- خيار `py scripts/pipeline/download_books.py --calibrate` يستخرج 3–5 صفحات عينة من كل كتاب في `data/raw/_samples_preview.md` للتأكد العيني من علامات الحواشي في كل طبعة (وخاصة حدود شرح السيوطي/السندي في سنن النسائي `829`) قبل تشغيل التحليل الشامل في `Phase 2`.

---

## 2. معيار اكتمال `Phase 1`
- [ ] وجود 14 ملف JSON سليمة في `data/raw/` (بتقرير `succeeded == 14, failed == 0`).
- [ ] *(تذكير تنظيمي: بعد اكتمال بناء `data/sunnah.db` واجتياز الاختبارات، يمكنك حذف `data/raw/` إن أردت توفير المساحة).*
