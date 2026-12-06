# المواصفة 00: تهيئة الهيكل ونماذج البيانات بـ `py` الجاهز (`Phase 0 Spec`)

> **المرجع الأعلى:** [`00_MASTER_PLAN_A_TO_Z.md`](../00_MASTER_PLAN_A_TO_Z.md) و[`03_ANTIGRAVITY_ARCHITECTURE_AND_TOOLS.md`](../03_ANTIGRAVITY_ARCHITECTURE_AND_TOOLS.md)  
> **الميزة الكبرى:** لا حاجة لـ `uv`، ولا `.venv`، ولا `MCP`، ولا تعديل `Environment Variables` أو `PATH`! كل شيء يعمل مباشرة بـ **`py` (`Python 3.13.7` + `SQLite 3.50.4 FTS5`)** الموجود على جهازك من المصنع.

---

## 1. التحقق السريع من البيئة (`py` فقط)
```powershell
py -c "import sqlite3, json, re, difflib, urllib.request, unittest; c=sqlite3.connect(':memory:'); c.execute('CREATE VIRTUAL TABLE t USING fts5(x)'); print('READY:', sqlite3.sqlite_version)"
```
*(اختياري فقط لتسريع التجميع العنقودي أثناء البناء لمرة واحدة: إذا رغبت يمكن تثبيت `rapidfuzz` عبر `py -m pip install rapidfuzz`، وإلا فالكود يدعم `difflib` المدمج افتراضياً بدون أي تبعية خارجية!).*

---

## 2. ملف `.gitignore` (في جذر الوركسبيس)
```gitignore
# Python cache
__pycache__/
*.py[cod]

# Local downloaded raw books & built SQLite database
data/raw/
data/*.db
data/*.db-wal
data/*.db-shm

# Transient parallel subagent shard files
researches/*/work/

# OS noise
Thumbs.db
.DS_Store
*.tmp
```

---

## 3. نماذج البيانات القياسية (`scripts/pipeline/common_models.py` — Stdlib فقط)

```python
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
import json

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = WORKSPACE_ROOT / "project_context" / "01_CORPUS_MANIFEST.json"
DATA_DIR = WORKSPACE_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
DEFAULT_DB_PATH = DATA_DIR / "sunnah.db"
RESEARCHES_DIR = WORKSPACE_ROOT / "researches"

GradeTier = Literal["sahih", "hasan", "mukhtalaf", "daif_consensus", "unknown"]
NarrationType = Literal["marfu", "qudsi", "muallaq", "mawquf", "maqtu"]


@dataclass(slots=True)
class RawExtractedItem:
    """Intermediate record after parsing pages & stripping isnad/commentary (before dedupe)."""
    book_id: int
    book_name: str
    tier: int
    authority_weight: int
    hadith_num: str | None
    hadith_num_int: int | None
    vol: str | None
    page_num: int | None
    chapter_ar: str
    sahabi_name: str
    matn_original: str
    matn_clean: str
    matn_word_count: int
    matn_hash: str
    grade_tier: GradeTier
    grade_authenticated_by: str = ""
    grade_weakened_list: list[str] = field(default_factory=list)  # يُقتصر عند الحفظ على أهم 3 بحد أقصى
    grade_note_ar: str = ""
    narration_type: NarrationType = "marfu"
    is_ahmad_only_in_majma: bool = False


@dataclass(slots=True)
class OtherSourceCitation:
    book_name: str
    book_id: int
    vol: str | None
    page_num: int | None
    hadith_num: str | None
    grade_short: str


@dataclass(slots=True)
class ZiyadahItem:
    book_name: str
    book_id: int
    vol: str | None
    page_num: int | None
    hadith_num: str | None
    grade_short: str
    extra_snippet_ar: str


@dataclass(slots=True)
class FinalHadithRow:
    """Single clean deduplicated row inserted into data/sunnah.db (no isnad, no consensus-weak)."""
    book_id: int
    hadith_num: str | None
    hadith_num_int: int | None
    vol: str | None
    page_num: int | None
    chapter_ar: str
    chapter_clean: str
    sahabi_name: str
    sahabi_clean: str
    matn_original: str
    matn_clean: str
    matn_word_count: int
    matn_hash: str
    grade_tier: Literal["sahih", "hasan", "mukhtalaf", "unknown"]
    grade_authenticated_by: str
    grade_weakened_by: str            # أهم 1 إلى 3 ممن ضعّفه بحد أقصى (نص مختصر أو JSON)
    grade_note_ar: str
    narration_type: NarrationType
    takhrij_other_sources: list[dict] = field(default_factory=list)
    ziyadat: list[dict] = field(default_factory=list)


def load_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
```

---

## 4. معيار اكتمال `Phase 0`
- [ ] إنشاء `.gitignore` ومجلدات `scripts/pipeline/`, `templates/prompts/`, `tests/`, `.agents/skills/`, `.agents/rules/`.
- [ ] نجاح أمر التحقق بـ `py` وطباعة `READY: 3.50.4` دون أي إعدادات إضافية.
