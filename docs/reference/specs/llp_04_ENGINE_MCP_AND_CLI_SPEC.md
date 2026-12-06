# المواصفة 04: أداة سطر الأوامر (`sunnah_cli.py`) والمُصدّر التفاعلي (`Phase 4a Spec — محدّثة بعد Stage B`)

> **الحالة:** **مرجع فعّال ومُحدَّث 100%** على المخطط النهائي المعتمد لقاعدة [`data/sunnah.db`](../../project_context/book_reports/15_GLOBAL_DB_BUILD_REPORT.md) (`65,143` متناً صافياً، `8,885` عنقود `cluster_id`، `15,881` حجر صحي غير مفهرس).  
> **المخرجات البرمجية:** `scripts/sunnah_cli.py` و`scripts/dorar_check.py`  
> **المعمارية:** بدون `MCP Server`؛ تعمل `scripts/sunnah_cli.py` مباشرة عبر `py` بمكتبات بايثون القياسية (`sqlite3`, `argparse`, `json`, `html`) وتخدم الوكيل الرئيسي والوكلاء الفرعيين بـ `< 20ms` للاستعلام.

---

## 1. فتح قاعدة البيانات بوضع القراءة المتزامن (`mode=ro`)
```python
from __future__ import annotations

import sqlite3
from pathlib import Path


def open_readonly(db_path: Path) -> sqlite3.Connection:
    """Open data/sunnah.db in lock-free WAL read-only mode safe for parallel subagents."""
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    conn.execute("PRAGMA mmap_size = 268435456;")
    conn.execute("PRAGMA cache_size = -64000;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    return conn
```

---

## 2. استعلام البحث الرئيسي بـ `FTS5 + BM25` (متوافق 100% مع الـ `DDL` الموحّد)

```sql
WITH fts_matches AS (
    SELECT
        rowid                             AS hadith_id,
        bm25(hadiths_fts, 10.0, 2.0, 1.0) AS bm25_score
    FROM hadiths_fts
    WHERE hadiths_fts MATCH :fts_query
)
SELECT
    h.id                      AS hadith_id,
    h.book_id                 AS book_id,
    b.name_ar                 AS book_name,
    b.edition_ar              AS edition_ar,
    b.tier                    AS tier,
    h.vol                     AS vol,
    h.page_num                AS page_num,
    h.hadith_num              AS hadith_num,
    h.chapter_ar              AS chapter_ar,
    h.sahabi_name             AS sahabi_name,
    h.matn_original           AS matn_original,
    h.grade_tier              AS grade_tier,
    h.grade_authenticated_by  AS grade_authenticated_by,
    h.grade_weakened_by       AS grade_weakened_by,
    h.grade_note_ar           AS grade_note_ar,
    h.narration_type          AS narration_type,
    h.takhrij_other_sources   AS takhrij_other_sources,
    h.ziyadat_json            AS ziyadat_json,
    h.cluster_id              AS cluster_id,
    m.bm25_score              AS bm25_score
FROM fts_matches m
JOIN hadiths h ON h.id = m.hadith_id
JOIN books b   ON b.book_id = h.book_id
WHERE b.tier IN (1, 2, 3)
  AND (
      h.narration_type IN ('marfu', 'qudsi', 'muallaq')
      OR (:include_mawquf = 1 AND h.narration_type = 'mawquf')
      OR (:include_maqtu = 1  AND h.narration_type = 'maqtu')
  )
ORDER BY b.tier ASC, m.bm25_score ASC
LIMIT :limit OFFSET :offset;
```

- **تنظيف استعلام `FTS5`:** دالة `build_safe_fts_query(raw_query)` تطبّع الكلمات عبر `normalize_ar` وتدعم `OR` / `AND` / `NOT` والعبارات المقتبسة `"..."` والسوابق `prefix*` (مثل `ابل* OR بعير* OR ناقه*`) مع الحماية من أخطاء علامات الترقيم.
- **العنقدة والزيادات (`cluster_id`):** بدلاً من الاعتماد على `ziyadat_json` (التي أُبقيت `'[]'` للتوافق)، تستثمر `sunnah_cli.py` حقل **`cluster_id`** (`8,885` عنقوداً في القاعدة) لجلب الروايات الشقيقة ذات الزيادات المستقلة أو **تعارض الرفع والوقف** (`marfu/qudsi` مقابل `mawquf/maqtu`) عبر الأمر `cluster` أو الخيار `--expand-clusters`.

---

## 3. الأوامر الفرعية لأداة `scripts/sunnah_cli.py`

| الأمر | الصيغة | الوظيفة |
|---|---|---|
| **`stats`** | `py scripts/sunnah_cli.py stats [--json]` | يعرض جدول الكتب الـ 14 (`hadith_count` و`citation_count` الإجمالي `90,930`) + توزيع `sahih / hasan / mukhtalaf / unknown` + توزيع الأنواع (`marfu/qudsi/muallaq/mawquf/maqtu`) + عدد العناقيد (`cluster_id`) + ملخص جدول الحجر الصحي `dropped_hadiths` (`15,881` منها `1,990` مربوط ببديل صحيح) و`build_metadata`. |
| **`search`** | `py scripts/sunnah_cli.py search "ابل* OR بعير*" [--tiers 1,2,3] [--grades sahih,hasan,mukhtalaf,unknown] [--include-mawquf] [--include-maqtu] [--expand-clusters] [--limit 30] [--out path.json]` | بحث فوري؛ يعرض النتائج الصافية مع `takhrij_other_sources` (`relation` + الصحابة الشواهد)، وعند تمرير `--expand-clusters` يرفق الروايات الشقيقة في نفس `cluster_id` (بما فيها تنبيه تعارض الرفع والوقف!). |
| **`cluster`** | `py scripts/sunnah_cli.py cluster gc_04374 [--out path.json]` | يجلب جميع الروايات المرتبطة بعنقود `cluster_id` محدد مرتّبة حسب الطبقة والدرجة، ويبرز تلقائياً هل العنقود **زيادات لفظية مستقلة** أم **تعارض رفع ووقف (`marfu` ↔ `mawquf/maqtu`)**. |
| **`batch-extract`** | `py scripts/sunnah_cli.py batch-extract --queries queries.json --out researches/<topic>/work/ [--tiers 1,2,3] [--include-mawquf] [--include-maqtu] [--expand-clusters] [--shard-size 50]` | ينفّذ قائمة الكلمات المفتاحية بالكامل بـ `0` توكن، يدمج النتائج الفريدة (مع وسم `matched_terms` وتوسيع `cluster_peers` اختيارياً)، ويقسمها إلى شرائح `shards/shard_01.json ...` + `extraction_stats.json`. |
| **`compile`** | `py scripts/sunnah_cli.py compile --data بيانات.json --meta meta.json --out researches/<topic>/` | يولّد ملفات الموسوعة الأربعة: `فهرس_ودليل_البحث.md` + `موسوعة_<الموضوع>_الشاملة.md` + `بيانات_<الموضوع>.json` + `موسوعة_وفهرس_<الموضوع>.html`. |
| **`audit`** | `py scripts/sunnah_cli.py audit --dir researches/<topic>/ [--allow-maqtu] [--allow-mawquf]` | يدقق آلياً تطابق الأعداد بين JSON/MD/HTML، واكتمال الموطن (`الكتاب، الطبعة، جـ/ص، الرقم، الحكم`)، وتقييد `mukhtalaf` بحد أقصى `3` مضعّفين مع وجود مصحّح، وخلو البحث من `maqtu` (إن لم يُصرَّح به)، وخلوّه من `daif_consensus`. |

---

## 4. أداة التحقق النادرة عند الطلب (`scripts/dorar_check.py`)
- تُشغَّل **فقط** عند وجود حديث مهم بقي بحكم `unknown` (قرار #2 — نحو `9,546` حديثاً في القاعدة، أبرزها في المطالب العالية والنسائي والمستدرك):
  `py scripts/dorar_check.py --hadith-id 4512`
- تفحص أولاً جدول `dorar_cache` داخل `data/sunnah.db`؛ وإن لم يوجد تجلب الحكم مرة واحدة بحد معدل (`1 req / 1.5s`) وتحفظه في `dorar_cache` للأبد.
- لا تعدّل `hadiths.grade_tier` تلقائياً إلا بطلب صريح، وتعرض نتيجة الدرر شفافةً للباحث.

---

## 5. قالب التصدير `HTML` التفاعلي (`templates/encyclopedia_template.html`)
يمتد من تصميم [`archive/بحث الابل/`](../../archive/) (واجهة عربية RTL بالتبويبات وشرائح الكتب) مع مواءمة كاملة لمخرجات `Stage B`:
1. بطاقة موطن دقيقة لكل حديث: `(الكتاب، الطبعة، جـ/ص، رقم الحديث، الباب، الصحابي)`.
2. شارة درجة لونية (`صحيح` / `حسن` / `مختلف فيه — الحكم للباحث` / `غير محكوم — يُراجع`) مع عرض **من صححه + أهم 1–3 ممن ضعفه** بوضوح، وإظهار شارة `موقوف` / `مقطوع` / `معلّق` عند الاقتضاء.
3. قائمة قابلة للطي (`<details>`) لمواضع التخريج المدمجة (`takhrij_other_sources`) مع إبراز **نوع العلاقة** (`مطابق` / `مختصر` / `تفرد أحمد في المجمع` / `معلق`) و**أسماء الصحابة الشواهد** عند تعدد الصحابة.
4. قائمة قابلة للطي للروايات الشقيقة في نفس العنقود (`cluster_id` — زيادات لفظية أو تنبيه تعارض الرفع والوقف).
5. بحث لحظي وفلاتر أوفلاين بالمتصفح (المحور / الكتاب / الطبقة / الدرجة / يحوي روايات شقيقة `cluster_id` / آثار مقطوعة).
