# تصميم قاعدة البيانات الصافية (`data/sunnah.db`) وخط أنابيب البناء الموحّد

تصف هذه الوثيقة **المخطط النهائي الموحّد (`Final Unified DDL`)** لقاعدة بيانات **SQLite 3.50+ (`FTS5 + WAL`)** بعد اعتماد خطة التفكيك المرحلي ([`04_per_book_plan.md`](./O&A/04_per_book_plan.md) و[`07_stage_b_breakdown_plan.md`](./O&A/07_stage_b_breakdown_plan.md))؛ حيث تتم التنقية وحذف الأسانيد وعزل الضعيف المتفق عليه في جدول حجر صحي غير مفهرس وحذف المكررات الصارمة وربط الزيادات بـ `cluster_id` **قبل الإدخال**.

---

## 1. مخطط قاعدة البيانات النهائي الموحّد (`SQLite DDL` — `data/sunnah.db`)

> **التطابق البرمجي:** هذا الـ `DDL` مطابق حرفياً لثابت `SUNNAH_DB_SCHEMA_DDL` في [`scripts/pipeline/common_models.py`](../scripts/pipeline/common_models.py) ومتوافق 100% مع استعلامات [`04_ENGINE_MCP_AND_CLI_SPEC.md`](./lower_level_planning/04_ENGINE_MCP_AND_CLI_SPEC.md) واختبارات `tests/test_db_gates.py`.

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA temp_store = MEMORY;

-- 1. جدول الكتب الـ 14 المعتمدة
CREATE TABLE books (
    book_id          INTEGER PRIMARY KEY,   -- رقم الكتاب في turath.io (مثل: 1681 للبخاري)
    slug             TEXT NOT NULL UNIQUE,  -- اسم مختصر إنجليزي (bukhari, muslim, ahmad...)
    tier             INTEGER NOT NULL CHECK (tier IN (1, 2, 3)),
    authority_weight INTEGER NOT NULL,
    name_ar          TEXT NOT NULL,
    edition_ar       TEXT NOT NULL,
    hadith_count     INTEGER DEFAULT 0,     -- عدد المتون الفريدة التي مثّلها هذا الكتاب في hadiths
    citation_count   INTEGER DEFAULT 0,     -- إجمالي مواضع هذا الكتاب (ممثّلة + مطوية في takhrij_other_sources)
    downloaded_at    TEXT
);

-- 2. جدول الأحاديث والآثار الصافي (مفهرس في FTS5 — بلا أسانيد، بلا مكررات متطابقة، بلا ضعيف متفق عليه)
CREATE TABLE hadiths (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id                 INTEGER NOT NULL REFERENCES books(book_id),
    hadith_num              TEXT,           -- رقم الحديث في الطبعة المعتمدة
    hadith_num_int          INTEGER,
    vol                     TEXT,           -- رقم الجزء / المجلد في المطبوع
    page_num                INTEGER,        -- رقم الصفحة في المطبوع
    chapter_ar              TEXT,           -- مسار الكتاب والباب
    chapter_clean           TEXT,

    -- المتن والصحابي/القائل فقط (بدون سلاسل الأسانيد!)
    sahabi_name             TEXT,           -- اسم الصحابي (أو التابعي/الإمام في الأثر المقطوع)
    sahabi_clean            TEXT,
    matn_original           TEXT NOT NULL,  -- المتن المشكول حرفياً للعرض والاقتباس
    matn_clean              TEXT NOT NULL,  -- المتن المطبّع بدون تشكيل لفهرس FTS5
    matn_word_count         INTEGER NOT NULL DEFAULT 0,
    matn_hash               TEXT NOT NULL,  -- بصمة المتن المطبّع

    -- طبقة الأحكام (المتفق على ضعفه والموضوع معزول في dropped_hadiths ولا يدخل hadiths أصلاً!)
    grade_tier              TEXT NOT NULL CHECK (grade_tier IN ('sahih', 'hasan', 'mukhtalaf', 'unknown')),
    grade_authenticated_by  TEXT NOT NULL DEFAULT '', -- من صححه أو حسّنه مع الموطن
    grade_weakened_by       TEXT NOT NULL DEFAULT '', -- في المختلف فيه فقط: أهم 1 إلى 3 ممن ضعّفه بحد أقصى مفصولين بـ '؛'
    grade_note_ar           TEXT NOT NULL DEFAULT '', -- ملخص نصي موجز للحكم (يُترك الترجيح للباحث في المختلف فيه)

    -- نوع النص (المقطوع محفوظ بدون إسناد ولا يخرج إلا بطلب صريح --include-maqtu)
    narration_type          TEXT NOT NULL DEFAULT 'marfu' CHECK (narration_type IN (
                                'marfu', 'qudsi', 'muallaq', 'mawquf', 'maqtu'
                            )),

    -- مواضع التخريج المدمجة والزيادات اللفظية والعنقدة العالمية
    takhrij_other_sources   TEXT NOT NULL DEFAULT '[]', -- JSON: بقية المواضع المطوية (الكتاب، الجزء، الصفحة، الرقم، الحكم، العلاقة)
    ziyadat_json            TEXT NOT NULL DEFAULT '[]', -- JSON: محفوظ للتوافق مع CLI والاختبارات + ملخصات هيكلية عند الحاجة
    cluster_id              TEXT                        -- رقم العنقود العالمي (مثل gc_00001) لربط الزيادات المستقلة وتعارض الرفع والوقف
);

-- 3. فهرس البحث السريع (FTS5) — مفهرس على hadiths فقط (لا يرى dropped_hadiths إطلاقاً!)
CREATE VIRTUAL TABLE hadiths_fts USING fts5(
    matn_clean,
    sahabi_clean,
    chapter_clean,
    content='hadiths',
    content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);

-- 4. جدول الحجر الصحي للضعيف المتفق عليه والموضوع (غير مفهرس في FTS5 — للتدقيق الجنائي فقط)
CREATE TABLE dropped_hadiths (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id                 INTEGER NOT NULL REFERENCES books(book_id),
    hadith_num              TEXT,
    hadith_num_int          INTEGER,
    vol                     TEXT,
    page_num                INTEGER,
    chapter_ar              TEXT,
    sahabi_name             TEXT,
    matn_original           TEXT NOT NULL,
    matn_clean              TEXT NOT NULL,
    matn_hash               TEXT NOT NULL,
    narration_type          TEXT NOT NULL DEFAULT 'marfu',
    drop_reason             TEXT NOT NULL DEFAULT '',
    grade_note_ar           TEXT NOT NULL DEFAULT '',
    raw_footnote            TEXT NOT NULL DEFAULT '',
    rescue_checked          INTEGER NOT NULL DEFAULT 1,
    rescued_into_hadith_id  INTEGER         -- NULL = بقي محجوراً عليه؛ أو رقم الصف إذا صحّ متنه من طريق آخر في القاعدة
);

-- 5. ذاكرة مؤقتة محلية للتحقق النادر عند الطلب من الدرر السنية (فقط لما بقي unknown)
CREATE TABLE dorar_cache (
    matn_hash       TEXT PRIMARY KEY,
    query_snippet   TEXT NOT NULL,
    dorar_grade     TEXT,
    dorar_raw_json  TEXT,
    fetched_at      TEXT NOT NULL
);

-- 6. سجل بيانات البناء والإصدار (للشفافية والتدقيق الآلي)
CREATE TABLE build_metadata (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL
);

-- فهارس مساعدة للتصفية السريعة والربط العنقودي والتدقيق
CREATE INDEX idx_hadiths_filter   ON hadiths(narration_type, grade_tier, book_id);
CREATE INDEX idx_hadiths_book_num ON hadiths(book_id, hadith_num_int);
CREATE INDEX idx_hadiths_hash     ON hadiths(matn_hash);
CREATE INDEX idx_hadiths_cluster  ON hadiths(cluster_id) WHERE cluster_id IS NOT NULL;
CREATE INDEX idx_dropped_book     ON dropped_hadiths(book_id, drop_reason);
CREATE INDEX idx_dropped_hash     ON dropped_hadiths(matn_hash);

-- أوامر إغلاق البناء الذرّي بعد الإدخال الجماعي:
-- INSERT INTO hadiths_fts(hadiths_fts) VALUES('rebuild');
-- INSERT INTO hadiths_fts(hadiths_fts) VALUES('optimize');
-- ANALYZE;
-- PRAGMA integrity_check;
-- PRAGMA journal_mode = WAL;
-- PRAGMA synchronous = NORMAL;
-- PRAGMA wal_checkpoint(TRUNCATE);
```

---

## 2. مراحل خط أنابيب البناء المعتمد (`Per-Book Stage A → Global Stage B`)

### أ. المرحلة 1 — التحميل المحمي (`scripts/pipeline/download_books.py`) ✅ مكتملة
- سحب الكتب الـ 14 المعتمدة + ملفات الفهارس (`*.meta.json`) إلى `data/raw/` (`166.59 MB`، `91,027` صفحة، `0` فشل).

### ب. المرحلة `Stage A` — البناء والاعتماد كتاباً تلو كتاب (`scripts/pipeline/parsers/p_*.py` + `local_dedupe.py` + `book_gate_runner.py`) ✅ مكتملة (`14/14 CERTIFIED`)
- لكل كتاب محلّل معزول يقطع الأحاديث بدقة حسب بنية طبعته الفعلية، يجرّد الأسانيد مع دعم رموز الترضّي اليونيكودية (`\uFD40-\uFD4F`) وحرف التحويل `ح`، يستخرج الأحكام من الحواشي/الذيول/وسوم `<s0>`، يعزل المتفق على ضعفه في الحجر الصحي (`*_dropped.jsonl`)، ويطوي المكرر الحرفي الصارم داخلياً (`internal_takhrij`) مع اجتياز بوابات الاعتماد الـ 6.
- المخرجات المرحلية المعتمدة محفوظة في `data/staged/{rank:02d}_{id}_{slug}.jsonl` و`*_dropped.jsonl`.

### ج. المرحلة `Stage B` — الدمج العالمي وبناء `data/sunnah.db` (`B0 → B1 → B2 → B3 → B4`)
مفصّلة بالكامل في [`07_stage_b_breakdown_plan.md`](./O&A/07_stage_b_breakdown_plan.md) و[`08_stage_b_roadmap.md`](./O&A/08_stage_b_roadmap.md):
1. **`B0` (`resolve_kinship_sahabi.py` + تنقية البخاري) ✅ مكتملة:** حلّ صلات القرابة المجرّدة (`3,450 ← 326`) واستكمال تنقية البخاري (`0` تسرب إسناد حقيقي، `3` صحابي فارغ، ووسم `13` معلق تمريض كـ `unknown`).
2. **`B1` (تثبيت المخطط والمعايرة العالمية):** توحيد الـ `DDL` وتحديث `common_models.py` و`.gitignore` وإصدار تقرير المعايرة `15a_stage_b_preflight.md`.
3. **`B2` (`scripts/pipeline/global_grading.py`):** مطابقة `is_ahmad_only_in_majma` (طيّ المطابق في أحمد وإنقاذ المتعارض كـ `mukhtalaf`)، توريث الحكم لـ `unknown` بحاجز الأمان السندي، تطبيق **حصانة الصحيحين**، مصالحة `mukhtalaf` بحد أقصى `3` مضعّفين، وإنقاذ المتون من الحجر الصحي ← `data/stage_b/b2_graded.jsonl` + `b2_quarantine.jsonl`.
4. **`B3` (`scripts/pipeline/global_dedupe.py`):** الدمج العالمي الصارم (`sim >= 0.88` و`len >= 0.80`) مع حاجز منع الانجراف المتعدي (`Transitive Drift Guard`) وحاجز المتون القصيرة (`< 4` كلمات) وحاجز **منع دمج المرفوع بالموقوف/المقطوع** + الاحتواء الآمن (`Subset-Superset` بوسم `(مختصر)`) + ربط الزيادات وتعارض الرفع والوقف بـ `cluster_id` ← `data/stage_b/b3_final_rows.jsonl`.
5. **`B4` (`scripts/pipeline/global_merge_and_build.py` + `tests/test_db_gates.py`):** البناء الذرّي لـ `data/sunnah.db` (`WAL + FTS5 + dropped_hadiths`) واجتياز البوابات الذهبية 1–4 وإصدار `15_GLOBAL_DB_BUILD_REPORT.md`.
