# المعمارية النهائية ومخطط قاعدة البيانات الموحّد (`Architecture & Schema`)

تصف هذه الوثيقة **البنية البرمجية الكاملة** لمحرك البحث العلمي في السنة النبوية، بدءاً من خط أنابيب البناء (`Stage A → Stage B0..B4`) وحتى **مخطط SQLite النهائي الموحّد (`Final Unified DDL`)** وطبقة الاستعلام والمهارات (`Phase 4`).

---

## 1. نظرة عامة على المعمارية الطبقية (`End-to-End Architecture`)

```text
[1] البيانات الخام (turath.io) -> data/raw/{book_id}.json + *.meta.json
        │   (scripts/pipeline/download_books.py)
        ▼
[2] Stage A — التحليل والاعتماد كتاباً تلو كتاب (14 / 14 CERTIFIED)
        │   • scripts/pipeline/diagnostics/inspect_*.py   (معايرة البنية الخام)
        │   • scripts/pipeline/parsers/p_*.py             (14 محللاً مخصّصاً + base_parser.py)
        │   • scripts/pipeline/local_dedupe.py            (الدمج الداخلي الصارم)
        │   • scripts/pipeline/book_gate_runner.py        (6 بوابات اعتماد + تقارير docs/reports/)
        ▼   -> data/staged/{rank:02d}_{book_id}_{slug}.jsonl + *_dropped.jsonl
[3] Stage B — الدمج العالمي وبناء قاعدة البيانات الصافية (B0 → B4)
        │   • B0: resolve_kinship_sahabi.py   (حل صلات القرابة + استكمال تنقية البخاري)
        │   • B1: inspect_stage_b_preflight.py (معايرة الشنغلز GLOBAL_SHINGLE_MAX_DF=600)
        │   • B2: global_grading.py           (توريث unknown + حصانة الصحيحين + إنقاذ المجمع + حاجز الإسناد/المتن)
        │   • B3: global_dedupe.py            (دمج صارم + حاجز الانجراف + احتواء آمن + عنقدة cluster_id)
        │   • B4: global_merge_and_build.py   (بناء ذرّي في sunnah.db.building -> os.replace)
        ▼   -> data/sunnah.db (183.42 MB | SQLite 3.50.4 | WAL + FTS5)
[4] Phase 4 — طبقة الباحث والذكاء الاصطناعي (Zero External Runtime Deps)
        ├── scripts/sunnah_cli.py             (stats | search | cluster | batch-extract | compile | audit)
        ├── scripts/dorar_check.py            (التحقق النادر لـ unknown + dorar_cache الدائم)
        ├── .agents/rules/GEMINI.md           (القواعد الـ 5 + بروتوكول منع الهلوسة — بالعربية وRTL)
        └── .agents/skills/                   (3 مهارات مستقلة مع قوالبها في resources/ وscripts/)
```

---

## 2. مخطط قاعدة البيانات النهائي الموحّد (`SQLite DDL` — `data/sunnah.db`)

> **تطابق برمجي مُختبَر آلياً:** هذا الـ `DDL` مطابق حرفياً لثابت `SUNNAH_DB_SCHEMA_DDL` في [`../scripts/pipeline/common_models.py`](../scripts/pipeline/common_models.py) وتتحقق منه تلقائياً حزمة [`../tests/test_unit_rules.py`](../tests/test_unit_rules.py).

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

    -- نوع النص (الموقوف والمقطوع محفوظان بلا أسانيد ولا يخرجان إلا بطلب صريح)
    narration_type          TEXT NOT NULL DEFAULT 'marfu' CHECK (narration_type IN (
                                'marfu', 'qudsi', 'muallaq', 'mawquf', 'maqtu'
                            )),

    -- مواضع التخريج المدمجة والعنقدة العالمية
    takhrij_other_sources   TEXT NOT NULL DEFAULT '[]', -- JSON: بقية المواضع المطوية (الكتاب، ج/ص، الرقم، الحكم، العلاقة، الشاهد)
    ziyadat_json            TEXT NOT NULL DEFAULT '[]', -- JSON: محفوظ للتوافق البرمجي (استُعيض عنه بالربط العنقودي cluster_id)
    cluster_id              TEXT                        -- رقم العنقود العالمي (مثل gc_04374) لربط الزيادات وتعارض الرفع والوقف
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
    rescued_into_hadith_id  INTEGER         -- NULL = بقي محجوراً عليه؛ أو رقم الصف البديل الصحيح في hadiths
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

-- الفهارس المساعدة
CREATE INDEX idx_hadiths_filter   ON hadiths(narration_type, grade_tier, book_id);
CREATE INDEX idx_hadiths_book_num ON hadiths(book_id, hadith_num_int);
CREATE INDEX idx_hadiths_hash     ON hadiths(matn_hash);
CREATE INDEX idx_hadiths_cluster  ON hadiths(cluster_id) WHERE cluster_id IS NOT NULL;
CREATE INDEX idx_dropped_book     ON dropped_hadiths(book_id, drop_reason);
CREATE INDEX idx_dropped_hash     ON dropped_hadiths(matn_hash);
```

---

## 3. تصميم طبقة التنقية والدمج (`Stage B` Internals)

| المرحلة | الملف | الخوارزميات والضوابط الرئيسة |
| --- | --- | --- |
| **`B0`** | `scripts/pipeline/resolve_kinship_sahabi.py` | فك صلات القرابة المجرّدة (`أبيه/جده/عمه/أمه`) من الإسناد الخام + إصلاح آخر تسربات البخاري. |
| **`B1`** | `scripts/pipeline/diagnostics/inspect_stage_b_preflight.py` | معايرة تكرار الشنغلز (`GLOBAL_SHINGLE_MAX_DF = 600`) وتثبيت حاجز الطول الدلالي `len(content_tokens) >= 4` لمنع تصادم عبارات قصيرة مثل `عن النبي ﷺ بمثله`. |
| **`B2`** | `scripts/pipeline/global_grading.py` | مطابقة `is_ahmad_only_in_majma`، توريث `unknown` بحاجز الأمان السندي، حصانة الصحيحين، حاجز الإسناد مقابل المتن (`is_kept_mukhtalaf_hadith_level` + `filter_non_self_weakeners`)، وتقييد المضعّفين إلى `<= 3`، وربط `dropped_hadiths` ببدائلها الصحيحة. |
| **`B3`** | `scripts/pipeline/global_dedupe.py` | الدمج العالمي الصارم (`sim >= 0.88`, `len >= 0.80`) عبر `rapidfuzz` مع حاجز الانجراف المتعدي (`Transitive Drift Guard`: فحص التطابق مع الممثّل الفعلي)، وحاجز فصل المرفوع عن الموقوف (`narration_class`)، والاحتواء الآمن (`Subset-Superset` بوسم `مختصر`)، وبناء العناقيد العالمية (`cluster_id` بحد أقصى `25` عضواً). |
| **`B4`** | `scripts/pipeline/global_merge_and_build.py` | بناء ذرّي كامل في `data/sunnah.db.building`، إغلاق البناء بـ `FTS5 rebuild/optimize + ANALYZE + integrity_check + WAL + wal_checkpoint(TRUNCATE)`، ثم استبدال ذرّي بـ `os.replace` واختبار ضغط `16` قارئاً متزامناً. |

---

## 4. تصميم طبقة التشغيل والمهارات (`Phase 4 Architecture`)

- **التزامن الآمن بلا أقفال:** جميع أوامر `scripts/sunnah_cli.py` تفتح `data/sunnah.db` بـ `file:...?mode=ro` + `PRAGMA query_only = ON` + `PRAGMA mmap_size = 268435456` + `PRAGMA cache_size = -64000` + `PRAGMA busy_timeout = 30000`.
- **تطبيع الاستعلام العربي (`build_safe_fts_query`):** يُوحّد الهمزات والألف المقصورة والتاء المربوطة ويزيل التشكيل والتطويل، مع الحفاظ الآمن على عوامل `FTS5` (`AND`, `OR`, `NOT`, `"..."`, `(...)`, `prefix*`).
- **المهارات المستقلة (`Self-Contained Skills`):** كل مهارة داخل `.agents/skills/<name>/` تجمع تعليماتها (`SKILL.md`) مع قوالبها ومواردها (`resources/` و`scripts/`) بما يتوافق مع نظام الكشف التدريجي (`Progressive Disclosure`) في Antigravity.
