# خطة التفكيك الهندسي والعلمي للمرحلة العالمية `Stage B` (`B0 → B1 → B2 → B3 → B4`)

> **السياق والوضع الراهن:** اكتملت **الخطوة 0** وجميع الكتب الـ **14 في المرحلة `Stage A`** بحالة **`✅ CERTIFIED`** في `data/staged/` (`83,567` سجلاً مقبولاً + `15,908` محجوراً عليها = **`99,475` سجلاً**، بمخطط موحد من `24` حقلاً، و`0` متون فارغة، و`0` تسربات HTML، واجتياز **`41/41`** اختبار وحدة).  
> **الهدف من هذه الوثيقة:** تفكيك المرحلة العالمية `Stage B` (بناء `data/sunnah.db`) إلى **5 خطوات فرعية معزولة وقابلة للتدقيق (`B0 → B1 → B2 → B3 → B4`)** لضمان دقة علمية وهندسية تقارب `99.5%` قبل إغلاق قاعدة البيانات النهائية.

---

## 1. القرارات العلمية والهندسية المعتمدة نهائياً لـ `Stage B`

اعتُمِدت القواعد الخمس التالية بشكل قطعي وتُعدّ **عقوداً ملزمة** لكل كود يُكتب في `Stage B`:

| # | القرار المعتمد | الترجمة الهندسية المباشرة في الكود |
| ---: | --- | --- |
| **1** | **خطوة تمهيدية مستقلة `B0`** | قبل أي دمج عالمي: حلّ **`3,444`** حالة صحابي بصيغة قرابة مجرّدة (`أبيه / جده / عمه / أمه...`) عبر الكتب الـ 11، واستكمال تنقية **صحيح البخاري (`1681`)**: إصلاح `#7102` + الـ `59` صحابياً فارغاً + طيّ الـ `5` إحالات طرق مختصرة + تحويل **معلّقات صيغة التمريض** في البخاري إلى `unknown` لترث حكمها الحقيقي في `B2`. |
| **2** | **مصير ما يتبقى `unknown` بعد التوريث** | تبقى السجلات التي لا تجد نظيراً محكوماً عبر الكتب الـ 14 داخل جدول `hadiths` بوسم **`grade_tier = 'unknown'`**، مع توجيه وكيل البحث وقت الاستعلام إلى التحقق منها عند الحاجة عبر `scripts/dorar_check.py` (والاحتفاظ بالنتيجة في `dorar_cache`). |
| **3** | **قاعدة «حصانة الصحيحين» (`Sahihayn Immunity`)** | أي متن ثبت مسنداً مرفوعاً/قدسياً في **صحيح البخاري (`1681`) أو صحيح مسلم (`1727`)** يبقى دائماً بوسم **`grade_tier = 'sahih'`** ولا ينزل أبداً إلى `mukhtalaf` بسبب تضعيف طريق آخر له في كتاب آخر (كأحمد أو الترمذي أو المستدرك أو مجمع الزوائد). أما إذا احتوت رواية أخرى على **زيادة لفظية مستقلة** مختلف فيها، فتحتفظ الرواية الزائدة بحكمها المستقل وتُربط بالصحيح عبر **`cluster_id`**. |
| **4** | **منع دمج المرفوع مع الموقوف أو المقطوع** | يُحظر دمج صف `marfu` / `qudsi` مع صف `mawquf` / `maqtu` في صف واحد حتى لو تطابق المتن حرفياً! بل **يبقيان صفّين مستقلين مربوطين بنفس `cluster_id`** حتى يرى الباحث فوراً علة **الرفع والوقف** عند التخريج. |
| **5** | **معالجة `is_ahmad_only_in_majma` في مجمع الزوائد (`61`)** | مطابقة الـ `1,267` حديثاً المقبولة في `10_61_majma_zawaid.jsonl`:<br>• إن طابقت حديثاً في `08_25794_ahmad.jsonl` ← تُطوى في مسند أحمد مع ترحيل حكم الهيثمي.<br>• إن طابقت حديثاً في **`08_25794_ahmad_dropped.jsonl`** (ضعّفه الأرنؤوط بينما صحّحه/حسّنه الهيثمي) ← **تُنقَذ وتُدرج كـ `mukhtalaf`** (مصحّحه: الهيثمي، مضعّفه: الأرنؤوط بمجلده وصفحته ورقمه).<br>• إن لم تجد تطابقاً في مسند أحمد (بسبب اختصار الهيثمي) ← **تبقى محفوظةً** دون حذف. |

---

## 2. القياسات الواقعية المسبقة على بياناتك الفعلية (`Empirical Pre-Flight Telemetry`)

أُجري فحص برمجي فعلي في الذاكرة (`RAM`) على كامل الـ **`99,475`** سجلاً في `data/staged/` قبل كتابة هذه الخطة، وأظهر الأرقام الحقيقية التالية:

1. **الأداء والمكتبات المتاحة على جهازك:**
   - تحميل كامل الـ `99,475` سجلاً: **`1.49` ثانية** | بناء فهرس `3-gram` عالمي (`1,198,500` ثلاثية فريدة): **`4.19` ثانية** | توليد `545,025` زوج مرشح (`min_shingles=2, max_df=600`): **`1.94` ثانية**!
   - مكتبة **`rapidfuzz 3.13.0`** مثبتة وجاهزة بالفعل على `py` (ونُبقي `difflib` احتياطياً تلقائياً)، ما يعني أن تشغيل `Stage B` كاملاً سيستغرق **أقل من 15–25 ثانية وبـ `0 Tokens`**!
2. **أرقام الخطوة التمهيدية `B0`:**
   - **صلات القرابة المجرّدة (`3,444` سجلاً):** `أبيه: 2,639`، `جده: 590`، `عمه: 95`، `أمه: 44`، `أبيها: 25`، `جدته: 19`، `أمها: 14`، `أبيهما: 7`، `خاله: 5`، `أخته: 4`، `امرأته: 1`، `أخيه: 1`.
   - **صحيح البخاري (`1681`):** `59` صحابياً فارغاً (أغلبها عطف `وقالت:` أو إحالات `#99 (م)`)، `1` تسرب إسناد حقيقي (`#7102`)، و`319` معلقاً منها معلقات بصيغة التمريض موثّقة أصلاً في `grade_note_ar` (`معلّق بصيغة التمريض...`).
3. **أرقام `B2` (الأحكام والتوريث والإنقاذ):**
   - **توريث `unknown` المبدئي (`13,791` سجل):** سنن النسائي (`829`) سيرث فوراً **`~3,000 / 5,296` (`~56.6%+`)**، المطالب العالية (`22804`) **`~723 / 4,292` (`~16.8%`)**، المستدرك (`1200`) **`~467 / 2,535` (`~18.4%`)**، مجمع الزوائد (`61`) **`~161 / 878` (`~18.3%`)**، الموطأ (`1699`) **`~53 / 375` (`~14.1%`)**.
   - **إنقاذ المتون من الحجر الصحي (`15,908` سجل):** بالتطابق الحرفي وحده وُجدت **`485`** حالة متطابقة مع متون مقبولة في كتب أخرى (وسترتفع مع التطابق القريب في `B2`)!
   - **مجمع الزوائد `is_ahmad_only_in_majma` (`1,267` مقبولاً):** **`889`** طابقت `ahmad.jsonl`، و**`282`** طابقت `ahmad_dropped.jsonl` (**ستُنقَذ كـ `mukhtalaf`!**)، و**`96`** غير مطابقة (تبقى محفوظةً).
   - **جودة `mukhtalaf` الحالية (`4,117` سجل):** `0` بدون مصحّح، `0` بدون مضعّف، `0` بأكثر من 3 مضعّفين!
4. **أرقام `B3` (الدمج والعنقدة):**
   - **التطابق الحرفي عبر الكتب (`matn_hash`):** `2,188` مجموعة تطوي `2,778` صفاً فورياً.
   - **تعارضات الرفع والوقف الحرفية (`marfu/qudsi` مقابل `mawquf/maqtu`):** **`27`** تطابقاً حرفياً مؤكداً عبر الكتب (مثل البخاري `#326` مرفوعاً مع المستدرك `#628` موقوفاً، والبخاري `#1278` مع ابن ماجه `#1577` وأحمد `#27303`) — سيحفظها قرار #4 كصفين مرتبطين بـ `cluster_id`.
   - **المتون شديدة القِصر (`< 4 كلمات`):** `161` سجلاً عبر الكتب الـ 14 (تتطلب حاجز حماية صارم ضد الدمج الضبابي).

---

## 3. المعمارية المرئية الكاملة لـ `Stage B` (`5 خطوات بنقاط حفظ بينية`)

```mermaid
flowchart TD
    S_IN["data/staged/ (14x .jsonl + 14x _dropped.jsonl = 99,475 سجل)"]

    B0["B0: التنقية التمهيدية — حل 3,444 صلة قرابة + تنقية البخاري (#7102 + 59 صحابي + معلقات التمريض)"]
    B1["B1: تثبيت العقد والـ DDL الموحّد + تحديث common_models و .gitignore + معايرة Stage B"]
    B2["B2: محرك الأحكام (global_grading.py) — توريث unknown + is_ahmad_only + حصانة الصحيحين + إنقاذ الحجر الصحي"]
    B3["B3: محرك الدمج (global_dedupe.py) — الدمج الصارم + الاحتواء الآمن + فصل الرفع والوقف + cluster_id"]
    B4["B4: البناء الذرّي لـ data/sunnah.db (WAL + FTS5 + dropped_hadiths) + البوابات الذهبية (test_db_gates.py)"]

    S_IN --> B0
    B0 -- "بوابة B0" --> B1
    B1 -- "بوابة B1" --> B2
    B2 -- "بوابة B2 + 40 عينة" --> B3
    B3 -- "بوابة B3 + الاختبارات الذهبية" --> B4
```

---

## 4. المخطط النهائي الموحّد لقاعدة البيانات (`Final Unified DDL — data/sunnah.db`)

يُعالج هذا المخطط الفجوة الوثائقية بين [02_DATABASE_SCHEMA_AND_PIPELINE.md](../02_DATABASE_SCHEMA_AND_PIPELINE.md) و[04_per_book_plan.md](./04_per_book_plan.md)، ويضمن توافقاً كاملاً 100% مع أداة `scripts/sunnah_cli.py` في المرحلة 4 ومع اختبارات `tests/test_db_gates.py`:

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA temp_store = MEMORY;

-- 1. جدول الكتب الـ 14 المعتمدة
CREATE TABLE books (
    book_id          INTEGER PRIMARY KEY,
    slug             TEXT NOT NULL UNIQUE,
    tier             INTEGER NOT NULL CHECK (tier IN (1, 2, 3)),
    authority_weight INTEGER NOT NULL,
    name_ar          TEXT NOT NULL,
    edition_ar       TEXT NOT NULL,
    hadith_count     INTEGER DEFAULT 0,       -- عدد المتون الفريدة التي مثّلها هذا الكتاب في hadiths
    citation_count   INTEGER DEFAULT 0,       -- إجمالي مواضع هذا الكتاب (ممثّلة + مطوية في takhrij_other_sources)
    downloaded_at    TEXT
);

-- 2. جدول الأحاديث والآثار الصافي (مفهرس في FTS5 — بلا أسانيد، بلا مكررات متطابقة، بلا ضعيف متفق عليه)
CREATE TABLE hadiths (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id                 INTEGER NOT NULL REFERENCES books(book_id),
    hadith_num              TEXT,
    hadith_num_int          INTEGER,
    vol                     TEXT,
    page_num                INTEGER,
    chapter_ar              TEXT,
    chapter_clean           TEXT,

    sahabi_name             TEXT,
    sahabi_clean            TEXT,
    matn_original           TEXT NOT NULL,
    matn_clean              TEXT NOT NULL,
    matn_word_count         INTEGER NOT NULL DEFAULT 0,
    matn_hash               TEXT NOT NULL,

    grade_tier              TEXT NOT NULL CHECK (grade_tier IN ('sahih', 'hasan', 'mukhtalaf', 'unknown')),
    grade_authenticated_by  TEXT NOT NULL DEFAULT '',
    grade_weakened_by       TEXT NOT NULL DEFAULT '', -- في mukhtalaf: أهم 1 إلى 3 مضعّفين بحد أقصى مفصولين بـ '؛'
    grade_note_ar           TEXT NOT NULL DEFAULT '',

    narration_type          TEXT NOT NULL DEFAULT 'marfu' CHECK (narration_type IN (
                                'marfu', 'qudsi', 'muallaq', 'mawquf', 'maqtu'
                            )),

    takhrij_other_sources   TEXT NOT NULL DEFAULT '[]', -- JSON: جميع المواضع الأخرى (من نفس الكتاب + الكتب الأخرى + وسم 'مختصر' إن طُوي)
    ziyadat_json            TEXT NOT NULL DEFAULT '[]', -- JSON: محتفظ به للتوافق مع CLI/الاختبارات + ملخصات هيكلية عند الحاجة
    cluster_id              TEXT                        -- ربط الروايات ذات الزيادات الفقهية المستقلة أو تعارض الرفع والوقف (مثل gc_00001)
);

-- 3. فهرس البحث السريع (FTS5) — على hadiths فقط (لا يرى dropped_hadiths إطلاقاً!)
CREATE VIRTUAL TABLE hadiths_fts USING fts5(
    matn_clean,
    sahabi_clean,
    chapter_clean,
    content='hadiths',
    content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);

-- 4. جدول الحجر الصحي (غير مفهرس في FTS5 — للمراجعة الجنائية والتدقيق فقط)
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
    rescued_into_hadith_id  INTEGER                     -- NULL = بقي محجوراً عليه؛ أو رقم الصف إذا استُغني عن سنده الضعيف لوجود متن صحيح بديل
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

## 5. التفصيل الهندسي الدقيق لكل خطوة (`B0 → B4`)

### الخطوة `B0`: التنقية التمهيدية قبل الدمج (`Kinship Sahabi Resolution + Bukhari Polish`)
- **الملفات المستهدفة:**
  - تحديث [p_1681_bukhari.py](../../../scripts/pipeline/parsers/p_1681_bukhari.py) و[book_gate_runner.py](../../../scripts/pipeline/book_gate_runner.py)
  - إنشاء وتشغيل `scripts/pipeline/resolve_kinship_sahabi.py` (تقرير التدقيق: `project_context/book_reports/00_b0_prep_report.md`)
- **1. استكمال تنقية صحيح البخاري (`01_1681`):**
  1. إصلاح حالة تسرّب الإسناد الحقيقية الوحيدة **`#7102`**.
  2. طيّ الإحالات المختصرة الـ **`5`** بلا متن (مثل `#99 (م)`) في `internal_takhrij` كما في بقية الكتب.
  3. حلّ الـ **`59` صحابياً فارغاً** عبر: (أ) وراثة الصحابي من الحديث السابق في حالات العطف الصريح (`وَقَالَتْ:`، `وَبِإِسْنَادِهِ`، `وَعَنْهُ`)، و(ب) استخراج اسم الصحابي من مطلع المتن في حالات مثل `#330` (`وَكَانَ ابْنُ عُمَرَ يَقُولُ...`).
  4. **ضبط معلقات صيغة التمريض في البخاري:** أي سجل `narration_type == "muallaq"` يحتوي `grade_note_ar` على `صيغة التمريض` ← يُغيَّر `grade_tier` من `sahih` إلى **`unknown`** (مع بقاء معلقات الجزم وجميع المسند `sahih`، وبقاء `1681` مجتازاً للبوابة 4 كـ `PARTIAL_INHERITANCE_BOOK_IDS` أو استثناء صريح لتلك المعلقات الممرّضة القليلة!) حتى ترث حكمها الحقيقي من بقية الكتب في `B2`.
  5. إعادة تشغيل `py -m scripts.pipeline.book_gate_runner --book 1681`.
- **2. حلّ `3,444` صلة قرابة مجرّدة (`أبيه / جده / عمه / أمه / أمها / جدته`) عبر الكتب الـ 11:**
  - **المسار الهرمي ذو 4 طبقات (بلا لمس يدوي لملفات `data/raw/` بأداة `read_file`):**
    1. **الطبقة 1 — مسانيد أحمد الفردية (`25794`):** تحليل الجزء الأخير (`leaf`) من `chapter_ar` (`مسند <اسم الصحابي>` بعد استبعاد العناوين الجماعية/الإقليمية كـ `مسند الأنصار / القبائل / النساء / الشاميين / الكوفيين / البصريين / المكيين / المدنيين`) ← يحلّ فوراً أغلب مسند أحمد! *(مع الانتباه لفصل الشجرة الأم `مسند العشرة > مسند الخلفاء > مسند عمر` وأخذ الورقة الأخيرة فقط `مسند عمر`!).*
    2. **الطبقة 2 — استقراء السند الخام من `data/raw/{book_id}.json` + جدول أنساب التابعين/الرواة المعياري (`CANONICAL_KINSHIP_MAP`):** تماماً مثل الأسلوب الذي نجح بنسبة **100%** في الموطأ وموارد الظمآن والمستدرك — مطابقة نمط `عن <الابن/الحفيد> عن أبيه` أو `عن أبيه عن جده` في السند الخام للحديث (برقمه وصفحته) مع استخراج اسم الأب من نسب الابن (`سالم بن عبد الله بن عمر عن أبيه ← عبد الله بن عمر`، `أبو بردة عن أبيه ← أبو موسى الأشعري`، `عمرو بن شعيب عن أبيه عن جده ← عبد الله بن عمرو بن العاص`، `بهز بن حكيم عن أبيه عن جده ← معاوية بن حيدة`، `هشام بن عروة عن أبيه ← عروة بن الزبير`، `عروة عن خالته ← عائشة`، `عبد الله بن بريدة عن أبيه ← بريدة بن الحصيب`، `سعد بن إبراهيم عن أبيه ← إبراهيم بن عبد الرحمن`، `أبو بكر بن أبي موسى عن أبيه ← أبو موسى الأشعري`، `أبو أمامة بن سهل عن أبيه ← سهل بن حنيف`، `مصعب بن سعد عن أبيه ← سعد بن أبي وقاص`، `عمر بن سعد عن أبيه ← سعد بن أبي وقاص`، `سعيد بن جبير`... إلخ)، وحفظ الصيغة الواضحة مثل `أَبِي مُوسَى الْأَشْعَرِيِّ` أو `أَبِيهِ (عَبْدِ اللهِ بْنِ عُمَرَ)` عندما يُستنتج من الأب.
    3. **الطبقة 3 — التحقق الإضافي:** إذا بقي الابن مجهول الأب في طبعة معينة، يُحفظ السياق المنسوب (`أَبِيهِ — عن <اسم الابن>`) بدلاً من `أَبِيهِ` المبهمة، ويُكمَّل بـ **الطبقة 4 (توريث الصحابي عبر الكتب المتطابقة في `B3`)**.
- **بوابة اعتماد `B0`:** هبوط `KinOnly` من `3,444` إلى **`< 350` (`>= 90%` محلول)**، هبوط `isnad_leak` في البخاري إلى **`<= 1` (كلام مباشر فقط؛ `#7102 = 0`)**، هبوط `EmptySah` في البخاري من `59` إلى **`< 10`**، ونجاح **`100%`** من `tests/test_unit_rules.py`!

---

### الخطوة `B1`: تثبيت العقد والمخطط والمعايرة العالمية (`Schema Lock & Cross-Book Diagnostics`)
- **المهام الدقيقة:**
  1. تحديث [02_DATABASE_SCHEMA_AND_PIPELINE.md](../02_DATABASE_SCHEMA_AND_PIPELINE.md) بالمخطط الموحّد في القسم 4 أعلاه (`cluster_id` + `dropped_hadiths` + `build_metadata` + `citation_count`).
  2. تحديث [common_models.py](../../../scripts/pipeline/common_models.py): إضافة `STAGE_B_DIR = DATA_DIR / "stage_b"`، وحقول `DroppedHadithRow`، و`citation_count` إن لزم، وضمان تطابق `FinalHadithRow` مع الـ `DDL` الموحّد.
  3. إضافة `data/stage_b/` إلى `.gitignore` (ملفات النقاط البينية الكبيرة لا تدخل Git).
  4. إنشاء وتشغيل سكربت المعايرة العالمية `scripts/diagnostics/inspect_stage_b_preflight.py` (بعد `B0`) وإصدار تقرير صغير `project_context/book_reports/15a_stage_b_preflight.md` يوثّق:
     - أرقام ما بعد `B0` الدقيقة لكل كتاب.
     - معايرة `GLOBAL_SHINGLE_MAX_DF` (المثالي: `600` أو `800`) و`min_shared_shingles` (`2`).
     - توثيق أرقام **الاختبارات الذهبية الفعلية** من `data/staged/` (أرقام البخاري `#843` ومسلم `#595` و`#597` في التسبيح، ومسلم `#360` وأبي داود `#184` ونظائرهما الفعلية في مسند أحمد طبعة الرسالة في لحوم الإبل ومباركها، وأمثلة تطابق `tier=3` مع `tier=1`، وأمثلة حقيقية لـ `marfu` مقابل `mawquf`).

---

### الخطوة `B2`: محرك الأحكام والتوريث والإنقاذ (`scripts/pipeline/global_grading.py`)
يقرأ ملفات `data/staged/` (بعد `B0`) ويُنتج نقطتي الحفظ البينيتين `data/stage_b/b2_graded.jsonl` و`data/stage_b/b2_quarantine.jsonl` + تقرير التدقيق `project_context/book_reports/15b_stage_b_grading_report.md`:

1. **المرحلة الفرعية `B2.1` — بناء فهرس المطابقة العالمية (في الذاكرة خلال ~6 ثوانٍ):**
   - فهرس `matn_hash` + فهرس `3-gram` العكسي (`GLOBAL_SHINGLE_MAX_DF = 600`) لجميع السجلات المقبولة (`~83.5K`) والسجلات المعزولة (`~15.9K`).
   - استخدام `rapidfuzz.fuzz.token_sort_ratio` (مع احتياطي `difflib`) لقياس التشابه السريع.
2. **المرحلة الفرعية `B2.2` — معالجة `is_ahmad_only_in_majma` (`1,267` مقبولاً في `10_61`):**
   - مطابقة كل سجل `is_ahmad_only_in_majma == True` مع سجلات `25794` (بشرط `matn_hash` مطابق أو `sim >= 0.72` أو `containment >= 0.80` مع `shared >= 4`):
     - **حالة أ (طابق في `ahmad` المقبول — `~889`):** وسمه ليُطوى داخل سجل أحمد مع ترحيل حكم الهيثمي إلى `takhrij_other_sources` و`grade_note_ar` (وإن كان حكم أحمد `unknown` يرث حكم الهيثمي).
     - **حالة ب (طابق في `ahmad_dropped` — `~282`):** **إنقاذ الحديث (قرار #5)!** يُدمج سجل الهيثمي مع بيانات موضع أحمد وحكم الأرنؤوط ويُصنَّف **`mukhtalaf`**:
       - `grade_authenticated_by`: `الهيثمي في مجمع الزوائد (<جـ>/<ص> رقم <رقم>)`
       - `grade_weakened_list`: `[الأرنؤوط في مسند أحمد (<جـ>/<ص> رقم <رقم>)]`
       - ويُوسم نظيره في `b2_quarantine.jsonl` بأن له بديلاً منقذاً (`rescued_reason = 'majma_haythami_mukhtalaf'`).
     - **حالة ج (لم يطابق — `~96`):** يبقى سجلاً مقبولاً مستقلاً دون حذف!
3. **المرحلة الفرعية `B2.3` — إنقاذ المتون من الحجر الصحي (`Quarantine Rescue` على الـ `15,908` سجل):**
   - لكل سجل في `*_dropped.jsonl` (`matn_word_count >= 4`):
     - نبحث عن نظير **صحيح أو حسن** (`grade_tier in ('sahih', 'hasan')`) من نفس فئة الرفع (`narration_type` متوافقة) في الكتب المقبولة بمطابقة صارمة (`matn_hash` أو `sim >= 0.85` و`len_ratio >= 0.75` و`shared >= 4`).
     - **المهم علمياً:** لا ندخل الإسناد الضعيف كصف مستقل في `hadiths`؛ بل:
       - إن كان السجل الضعيف يحتوي على متن مطابق لمتن صحّ في كتاب آخر ← يُوسم في `dropped_hadiths` بـ `rescued_into_hadith_id` (مما يوثّق أن **المتن نفسه محفوظ في القاعدة بطريقه الصحيح ولم يضِع**).
       - **استثناء `mukhtalaf` عبر الكتب:** إذا كان السجل في `*_dropped.jsonl` من كتابٍ ضعّف إسناده (مثلاً أبو داود أو ابن ماجه أو أحمد)، ووجدنا نفس المتن في كتابٍ آخر **صحّحه غير الصحيحين** (مثل الترمذي أو ابن خزيمة أو الحاكم أو الهيثمي أو الألباني في الموارد) ← لا يُسقط السجل المصحَّح طبعاً، بل يراعي `B2.4` التوثيق الصحيح لتعارض الأحكام!
4. **المرحلة الفرعية `B2.4` — قاعدة «حصانة الصحيحين» + مصالحة `mukhtalaf` (`MAX_WEAKENERS = 3`):**
   - لكل مجموعة متون متطابقة صارماً (`sim >= 0.88` و`len_ratio >= 0.80` ضمن نفس فئة الرفع):
     - **حصانة الصحيحين (قرار #3):** إذا ضمت المجموعة حديثاً مسنداً مرفوعاً/قدسياً من **البخاري (`1681`) أو مسلم (`1727`)** ← الحكم النهائي للمجموعة **`sahih` قطعاً**، ولا يُدرج أي تضعيف لطرق أخرى كـ `mukhtalaf`!
     - **غير الصحيحين:**
       - إذا اتفقت الكتب المصحِّحة/المحسِّنة دون تعارض ← يُؤخذ الحكم الأعلى (`sahih` ثم `hasan`) مع تدوين المصحّح الأوثق.
       - إذا اجتمع مصحّح/محسّن واحد على الأقل مع مضعّفٍ واحد أو أكثر (من `mukhtalaf` أو من تضعيف صريح لنفس المتن والصحابي في كتاب آخر) ← **`mukhtalaf`** مع:
         - `grade_authenticated_by`: المصحّح/المحسّن الأعلى أولوية (مع موطنه).
         - `grade_weakened_by`: **أهم 1 إلى 3 مضعّفين بحد أقصى** مرتّبين حسب جدول الأولوية العلمية (`الذهبي` ← `شعيب الأرنؤوط` ← `الألباني` ← `ابن حجر` ← `الدارقطني / أبو حاتم / البخاري / أحمد` ← `الهيثمي` ← `الأعظمي` ← `حسين سليم أسد`).
5. **المرحلة الفرعية `B2.5` — توريث الحكم لـ `unknown` (`13,791+` سجل):**
   - **توريث القبول (`sahih` / `hasan` / `mukhtalaf`):** كل سجل `unknown` يطابق (`matn_hash` أو `sim >= 0.80` و`len_ratio >= 0.72` و`shared >= 4` أو `containment >= 0.88` مع `short >= 5w` ونفس فئة الرفع) سجلاً محكوماً في كتاب آخر ← يرث حكمه مع توثيق صريح في `grade_note_ar` (`ورث الحكم من <اسم الكتاب> رقم <الرقم>`).
   - **القاعدة العلمية الحافظة عند مطابقة `unknown` مع `dropped` فقط (بلا أي مصحّح في الـ 14 كتاباً):**
     - إذا كان التضعيف في الكتاب الآخر **تضعيف إسناد فقط** (`إسناده ضعيف / منقطع / فيه فلان`) ← **لا يُحذف سجل النسائي أو المطالب أو المستدرك!** لأن إسناد النسائي قد يكون أصح من إسناد أحمد؛ بل يبقى `unknown` مع إضافة تنبيه مفيد في `grade_note_ar`: `تنبيه: ورد متنه بإسناد ضعيف في <الكتاب> — يُتحقق من إسناد هذه الرواية عبر الدرر`.
     - إذا كان الحكم في الكتاب الآخر **حكماً صريحاً على المتن بالوضع/البطلان (`موضوع / باطل / لا أصل له / كذب`)** مع تطابق صارم (`>= 0.88` + `len >= 0.80`) وتطابق الصحابي وغياب أي مصحّح في الـ 14 كتاباً ← يُنقل بحذر إلى `b2_quarantine.jsonl` مع `drop_reason = 'inherited_mawdu_matn'` وعرض عيناته في تقرير التدقيق للمراجعة!
   - **ما بقي `unknown` (قرار #2):** يبقى في `b2_graded.jsonl` بوسم `grade_tier = 'unknown'`.

---

### الخطوة `B3`: محرك الدمج العالمي والاحتواء والعنقدة (`scripts/pipeline/global_dedupe.py`)
يقرأ `data/stage_b/b2_graded.jsonl` ويُنتج `data/stage_b/b3_final_rows.jsonl` + تقرير التدقيق `project_context/book_reports/15c_stage_b_dedupe_report.md`:

1. **الحواجز الصارمة الأربعة (`Hard Guardrails`):**
   - **حاجز الرفع والوقف (قرار #4):** تقسيم السجلات إلى فئتين لا تندمجان أبداً في `Merge` أو `Subset`:
     - الفئة (أ) **نبوي:** `marfu`, `qudsi` (و`muallaq` النبوي يمكن أن يُطوى كموضع تخريج تحت `marfu` مسند مطابق له تماماً، أو يُربط بـ `cluster_id`).
     - الفئة (ب) **أثر:** `mawquf` (قول صحابي) و`maqtu` (قول تابعي/إمام) — ولا يُدمج `mawquf` مع `maqtu` أيضاً!
     - وعند تطابق فئة (أ) مع فئة (ب) (`sim >= 0.72` أو `containment >= 0.85`) ← يُربطان معاً بنفس **`cluster_id`** دون دمج!
   - **حاجز المتون شديدة القِصر (`< 4` كلمات دلالية — `161` سجلاً):** يُمنع الدمج الضبابي عليها تماماً؛ لا تندمج إلا عند تطابق `matn_hash` التام + نفس `narration_type` + توافق `sahabi_name`.
   - **حاجز منع الانجراف المتعدي في `Union-Find` (`Transitive Drift Guard`):** بعد تشكيل مكونات الدمج الأولية (`Merge`)، يُختار الممثّل الأعلى نقاطاً لكل مكوّن، ثم يُفحص كل عضو مقابل الممثّل مباشرةً: أي عضو يقلّ تشابهه المباشر مع الممثّل عن **`0.84`** أو تقلّ نسبة طوله عن **`0.78`** ← يُفصل من الدمج ويبقى صفاً مستقلاً مرتبطاً بنفس **`cluster_id`**! *(هذا يمنع سلاسل `A~B~C` من دمج حديثين متباعدين عبر وسيط!).*
   - **حاجز حماية الاحتواء (`Safe Subset-Superset`):** لا يُطوى متن قصير داخل متن طويل بوسم `(مختصر)` إلا إذا تحققت **جميع الشروط الأربعة معاً**:
     1. `containment = shared / len(short_set) >= 0.90` و`length_ratio < 0.80`.
     2. `len(short_content_tokens) >= 5` (حتى لا تبتلع جملة طويلة حديثاً مستقلاً قصيراً من 3–4 كلمات مثل *«الصلاة نور»*!).
     3. نفس فئة `narration_type` (نبوي مع نبوي).
     4. توافق الصحابي (أو تطابق `>= 8` كلمات دلالية نادرة متتالية/مشتركة عند اختلاف الصحابي مع خلوّ القصير من أي كلمات دلالية زائدة `uniq_short <= 1`).
2. **قواعد الترتيب واختيار الممثّل (`global_representative_score`):**
   ```python
   def global_representative_score(item: RawExtractedItem) -> int:
       # الصحيحان (1000 / 980) + درجة الحكم + نوع النص (المسند المرفوع فوق المعلق) + تمام المتن + وجود صحابي صريح
       sahabi_bonus = 40 if (item.sahabi_name and not is_bare_kinship(item.sahabi_name)) else 0
       return (
           item.authority_weight * 10
           + GRADE_SCORE.get(item.grade_tier, 0)      # sahih=400, hasan=250, mukhtalaf=150, unknown=50
           + TYPE_SCORE.get(item.narration_type, 0)   # marfu/qudsi=150, muallaq=20, mawquf=-50, maqtu=-200
           + min(item.matn_word_count, 220) * 2
           + sahabi_bonus
       )
   ```
   - **توريث الصحابي أثناء الدمج:** إذا كان الممثّل الفائز صحابيه فارغاً أو صلة قرابة مجرّدة، وأحد الأعضاء المطويين يحمل اسم صحابي صريحاً ← يُرقّى اسم الصحابي الصريح إلى الممثّل تلقائياً!
   - **طيّ `takhrij_other_sources` النظيف:** كل عضو مطوي (وكذلك جميع عناصر `internal_takhrij` الخاصة به وبالفائز!) تُجمع في `takhrij_other_sources` كقائمة JSON مرتّبة حسب `tier` و`authority_weight` بدون تكرار `(book_id, hadith_num)`، مع حقل `"relation": "مطابق"` أو `"مختصر"` أو `"تفرد أحمد في المجمع"`.
3. **العنقدة العالمية (`Global cluster_id` — بديل `difflib` الهشّ):**
   - على الصفوف النهائية بعد الدمج والاحتواء، تُربط بعنقود عالمي موحّد (`gc_00001`, `gc_00002`, ...) كل روايتين تحققان أياً من:
     1. روايتان متقاربتان بفروق لفظية/زيادات مستقلة: `0.55 <= sim < 0.88` و`shared_tokens >= 4` (أو `containment >= 0.82` حيث لدى القصير زيادات خاصة `uniq_short >= 2`).
     2. تعارض رفع ووقف (`marfu/qudsi` مقابل `mawquf/maqtu`) بتطابق `sim >= 0.72` أو `containment >= 0.85` و`shared_tokens >= 4`.
     3. عضوان كانا مرتبطين سابقاً بـ `local_cluster_id` داخل نفس الكتاب وبقيا صفّين منفصلين.
   - **حاجز الحد الأقصى لحجم العنقود (`Cluster Cap`):** لمنع تكوّن "عناقيد عملاقة" مشوشة، يُطبَّق فحص تشابه متوسط/حد أدنى على العناقيد الكبيرة (`size > 25`) لضمان تماسك العنقود موضوعياً.

---

### الخطوة `B4`: البناء الذرّي لـ `data/sunnah.db` + البوابات الذهبية (`scripts/pipeline/global_merge_and_build.py` + `tests/test_db_gates.py`)
1. **البناء الذرّي السريع (`~3–5` ثوانٍ):**
   - قراءة `data/stage_b/b3_final_rows.jsonl` + `data/stage_b/b2_quarantine.jsonl` + [01_CORPUS_MANIFEST.json](../01_CORPUS_MANIFEST.json).
   - الإنشاء في `data/sunnah.db.building` مع `PRAGMA journal_mode = MEMORY; PRAGMA synchronous = OFF;`.
   - إدخال `books` (14 صفاً مع حساب `hadith_count` و`citation_count` الدقيقين)، ثم `hadiths`، ثم `dropped_hadiths` (وربط `rescued_into_hadith_id` عبر `matn_hash`)، ثم `build_metadata`.
   - تشغيل `INSERT INTO hadiths_fts(hadiths_fts) VALUES('rebuild');` ← `optimize` ← `ANALYZE;` ← `PRAGMA integrity_check;` ← التحويل إلى `WAL` + `wal_checkpoint(TRUNCATE)`.
   - الاستبدال الذرّي: `os.replace("data/sunnah.db.building", "data/sunnah.db")`.
   - *(يدعم `global_merge_and_build.py` أيضاً خيار `--full` لإعادة تشغيل `B2 → B3 → B4` بالكامل بضغطة زر واحدة مستقبلاً، أو `--from-checkpoints` للبناء الفوري من مخرجات `B2/B3`!).*
2. **إنشاء وتشغيل `tests/test_db_gates.py` (البوابات الذهبية 1–4 على `data/sunnah.db` الحقيقية):**
   - **البوابة 1 (`WAL + 16 Concurrent Readers`):** وضع `WAL` + 16 قارئاً متزامناً (`mode=ro`) بـ `0` أخطاء قفل ومتوسط زمن `< 50ms`.
   - **البوابة 2 (`Completeness & Cleanliness`):** `14` كتاباً في `books`، مسند أحمد ممثَّل في `hadiths` + `takhrij_other_sources`، `0` درجات خارج `('sahih','hasan','mukhtalaf','unknown')`، `0` تسرب HTML/إسناد/سيوطي/سندي، وضجيج أسماء الرواة (`قتيبة/سفيان/قتادة`) نظيف، وتطابق `dropped_hadiths` مع خلوّ `hadiths_fts` منه.
   - **البوابة 3 (`Scholarly Rules`):** `mukhtalaf <= 3` مضعّفين، `maqtu` محفوظة بدون إسناد وقابلة للعزل، **حصانة الصحيحين** (صفر حديث مرفوع مسند للبخاري أو مسلم بدرجة `mukhtalaf`), و**فصل المرفوع عن الموقوف** (`cluster_id` يجمع الاثنين دون إخفاء الموقوف).
   - **البوابة 4 (`Golden Deduplication & Ziyadat/Cluster Cases`):**
     - التسبيح دبر الصلاة (`ثلاثا وثلاثين دبر`): ظهور رواية مسلم `#597` (`تمام المائة`) نظيفة، ودمج البخاري `#843` مع نظيره في مسلم `#595` بلا تكرار.
     - لحوم الإبل ومباركها (`لحوم الابل` / `مبارك الابل`): ظهور روايتي جابر بن سمرة (`مسلم #360`) والبراء بن عازب (`أبو داود #184` مدموجاً مع نظائره في أحمد والسنن) دون 15 نسخة مكررة، مع ظهور النهي عن الصلاة في مبارك الإبل بوضوح.
     - عدم تكرار `tier = 3` (المستدرك وابن خزيمة) لما طابق الأصول التسعة.
     - تطابق `is_ahmad_only` المنقذ (`~282` حديثاً في `mukhtalaf` بين الهيثمي والأرنؤوط).
3. **التقرير العالمي الختامي وتحديث الخارطة:**
   - إصدار `project_context/book_reports/15_GLOBAL_DB_BUILD_REPORT.md`.
   - تحديث الصف الأخير في [05_14_books_roadmap.md](./05_14_books_roadmap.md) إلى **`✅ CERTIFIED`** وتحديث `08_stage_b_roadmap.md`.

---

## 6. خريطة الملفات الجديدة والمحدّثة في `Stage B`

```text
<WORKSPACE_ROOT>/
├── data/
│   ├── staged/                                 # [محدّث في B0] الـ 14 كتاباً المعتمدة بعد حل القرابة وتنقية البخاري
│   ├── stage_b/                                # [جديد — مضاف لـ .gitignore] نقاط الحفظ البينية لـ B2 و B3
│   │   ├── b2_graded.jsonl                     # [B2] السجلات بعد التوريث والمصالحة والإنقاذ
│   │   ├── b2_quarantine.jsonl                 # [B2] الحجر الصحي النهائي بعد الإنقاذ
│   │   └── b3_final_rows.jsonl                 # [B3] الصفوف الفريدة النهائية + takhrij_other_sources + cluster_id
│   └── sunnah.db                               # [B4] قاعدة البيانات النهائية (WAL + FTS5 + dropped_hadiths)
├── scripts/
│   ├── diagnostics/
│   │   └── inspect_stage_b_preflight.py        # [B1] فحص المعايرة العالمية قبل B2/B3
│   └── pipeline/
│       ├── common_models.py                    # [B1] إضافة STAGE_B_DIR + DroppedHadithRow + مطابقة DDL
│       ├── parsers/p_1681_bukhari.py           # [B0] إصلاح #7102 + 59 صحابي + 5 إحالات + معلقات التمريض
│       ├── resolve_kinship_sahabi.py           # [B0] محرك حل صلات القرابة الـ 3,444 من السند الخام ومسانيد أحمد
│       ├── global_grading.py                   # [B2] التوريث + is_ahmad_only + حصانة الصحيحين + الإنقاذ
│       ├── global_dedupe.py                    # [B3] الدمج الصارم + الاحتواء الآمن + العنقدة cluster_id
│       └── global_merge_and_build.py           # [B4] المنسّق النهائي وباني data/sunnah.db الذرّي
├── tests/
│   ├── test_unit_rules.py                      # [B0/B2/B3] إضافة اختبارات وحدة للقرارات الخمسة
│   └── test_db_gates.py                        # [B4] اختبارات البوابات الذهبية 1–4 على data/sunnah.db
└── project_context/
    ├── 02_DATABASE_SCHEMA_AND_PIPELINE.md      # [B1] تحديث الـ DDL بالنسخة الموحدة
    ├── book_reports/
    │   ├── 15a_stage_b_preflight.md            # [B1] تقرير المعايرة العالمية
    │   ├── 15b_stage_b_grading_report.md       # [B2] تقرير تدقيق الأحكام والإنقاذ (+40 عينة)
    │   ├── 15c_stage_b_dedupe_report.md        # [B3] تقرير تدقيق الدمج والاحتواء والعنقدة (+40 عينة)
    │   └── 15_GLOBAL_DB_BUILD_REPORT.md        # [B4] التقرير العالمي الختامي لبناء sunnah.db
    └── O&A/
        ├── 07_stage_b_breakdown_plan.md        # هذه الوثيقة (المعمارية والقرارات والعقد)
        ├── 08_stage_b_roadmap.md               # خارطة التنفيذ البينية + بوابات كل خطوة + سجل التتبع
        └── 09_stage_b_prompts.md               # قوالب البرومبت الـ 5 الجاهزة للتشغيل (B0..B4)
```

> **ملاحظة حول المرحلة 4 التالية (بعد إتمام `B4`):** البوابة 5 في [05_VERIFICATION_AND_ACCEPTANCE_GATES.md](../05_VERIFICATION_AND_ACCEPTANCE_GATES.md) (التجربة الحية لبحث موضوعي كامل عبر `sunnah_cli.py` والمهارات) تنطلق مباشرةً بعد اعتماد `B4` في المرحلة 4 (`scripts/sunnah_cli.py` + `scripts/dorar_check.py` + `.agents/skills/` + `templates/`).
