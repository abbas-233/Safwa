# قوالب البرومبت الجاهزة للتشغيل (`Step 0` + `قالب كل كتاب` + `الدمج العالمي`)

> **قاعدة ذهبية لتوفير الكوتا:** ابدأ كل موجة (أو كل كتاب كبير مثل البخاري ومسند أحمد) في **محادثة جديدة نظيفة** (أو بعد `/compact`) مع إرفاق القالب المناسب أدناه؛ فكل قالب محصَّن بقيود صارمة تمنع قراءة ملفات الكتب الخام بأداة `read_file` وتُبقي الاستهلاك بحدود `15K–25K` توكن فقط لكل جلسة.

---

## القالب 0: برومبت التأسيس المشترك (`Step 0` — يُشغَّل مرة واحدة قبل الكتاب الأول)

````markdown
## المهمة: تنفيذ الخطوة 0 (`Step 0`) — تأسيس البنية التحتية لخطة «كتاباً تلو كتاب ثم الدمج العالمي»

### 1. السياق والملفات المرجعية (اقرأ هذه الملفات فقط)
1. @[project_context/O&A/04_per_book_plan.md]
2. @[project_context/O&A/05_14_books_roadmap.md]
3. @[project_context/O&A/03_مراجعة_منطقية_وهندسية_للمرحلة_3_والتعديلات_المقترحة.md]
4. @[scripts/pipeline/common_models.py]
5. @[scripts/pipeline/common_arabic.py]
6. @[tests/test_unit_rules.py]

### 2. قيود صارمة
- **يُحظر** استخدام `read_file` على أي ملف داخل `data/raw/*.json`.
- نستخدم **`py` (`Python 3.13`) ومكتباته القياسية فقط** (لا `uv` ولا `.venv`).

### 3. المطلوب تنفيذه بدقة
1. **تحديث `scripts/pipeline/common_arabic.py`:**
   - إضافة توسيع رموز اليونيكود الإسلامية (`﵁، ﵂، ﵃، ﵄، ﵏، ﵀، ﷿، ﷺ`) وإزالة رموز الصفحات `⦗...⦘` وفك كيانات HTML (`html.unescape`).
   - تحديث `TARADDI_RE` و`extract_sahabi_and_matn` لدعم رموز الترضي اليونيكودية وحرف التحويل `ح` (البدء من آخر إسناد قبل المتن) مع الحفاظ على قاعدة `Fail-Safe`.
2. **تحديث `scripts/pipeline/common_models.py`:**
   - إضافة الحقول `internal_takhrij`, `local_cluster_id`, `drop_reason`, `raw_footnote` إلى `RawExtractedItem`، وحقل `cluster_id` إلى `FinalHadithRow`.
3. **إنشاء 3 وحدات مشتركة جديدة في `scripts/pipeline/`:**
   - `base_parser.py`: الصنف الأساسي `BaseBookParser` ودوال مساعدة موحدة (تحميل `{id}.json` و`{id}.meta.json`، بناء مسار الباب `chapter_ar` من `indexes.headings`، دمج الصفحات، وتنظيف HTML).
   - `local_dedupe.py`: محرك التكرار الداخلي المتشدد (`Stage A - 2C`):
     - يدمج فقط المتطابقات الصارمة (`Jaccard/token_sort_ratio >= 0.90` **و** `length_ratio >= 0.85`) داخل نفس الكتاب ويحفظ المواضع الأخرى في `internal_takhrij`.
     - يربط المتقاربات ذات الفروق اللفظية (`0.55 <= similarity < 0.90`) بـ `local_cluster_id` **دون حذفها**.
   - `book_gate_runner.py`: أداة سطر أوامر `py -m scripts.pipeline.book_gate_runner --book <ID>` تشغّل محلل الكتاب المحدد، تفصل المقبول في `data/staged/{rank:02d}_{id}_{slug}.jsonl` والمعزول في `*_dropped.jsonl`، وتحسب بطاقة الدرجات (`Scorecard`) وتكتب التقرير تلقائياً في `project_context/book_reports/{rank:02d}_{id}_{slug}_report.md` شاملاً 30 عينة مراجعة (10 سليمة + 10 معزولة + 10 حدية/مكررة داخلياً).
4. **تحديث `.gitignore` بإضافة `data/staged/`، ثم تحديث وتشغيل `py -m unittest -v tests/test_unit_rules.py`** والتحقق من نجاح جميع الاختبارات (`0 failed`).
````

---

## القالب 1: برومبت تنفيذ كتاب منفرد (`Stage A: 2A + 2B + 2C`) — قابل للتكرار للكتب الـ 14

> **طريقة الاستخدام:** استبدل القيم الأربعة بين الأقواس `{...}` من جدول [`05_14_books_roadmap.md`](./05_14_books_roadmap.md) ثم الصقه للوكيل.  
> *(مثال للكتاب الأول: `RANK=01`, `BOOK_ID=1681`, `SLUG=bukhari`, `BOOK_NAME=صحيح البخاري`)*.

````markdown
## المهمة: تنفيذ المرحلة 2 و3 المنفردة (`Stage A: 2A + 2B + 2C`) لكتاب «{BOOK_NAME}» (`{BOOK_ID}`)

### 1. السياق والملفات المرجعية (اقرأ هذه الملفات فقط)
1. @[project_context/O&A/04_per_book_plan.md]
2. القسم الخاص بالكتاب رقم `{RANK}` (`{BOOK_ID}`) في @[project_context/O&A/05_14_books_roadmap.md]
3. @[scripts/pipeline/base_parser.py]
4. @[scripts/pipeline/local_dedupe.py]
5. @[scripts/pipeline/book_gate_runner.py]
6. @[scripts/pipeline/common_arabic.py]

### 2. قيود صارمة لمنع حرق التوكنز
1. **يُحظر حظراً قاطعاً** استخدام `read_file` على `data/raw/{BOOK_ID}.json` أو `data/raw/{BOOK_ID}.meta.json` أو طباعة نصوص الكتاب في الطرفية.
2. **يُحظر** إجراء أي بحث ويب (`search_web`).
3. لا تقم ببناء `data/sunnah.db` الآن؛ مهمتك تنتهي باعتماد الملف المرحلي لهذا الكتاب فقط داخل `data/staged/`.

### 3. خطوات التنفيذ الـ 3 بالترتيب
1. **الخطوة `2A` (الفحص البنيوي السريع في الذاكرة):**
   - شغّل سكربت تشخيص سريع (`scripts/diagnostics/inspect_{BOOK_ID}_{SLUG}.py`) يفحص كامل صفحات `{BOOK_ID}.json` في الذاكرة خلال ثانية واحدة ويطبع ملخصاً رقمياً (`< 50 سطراً`) لحالات الكتاب الخاصة (بداية المتن، أنماط الترقيم، الأوسمة، الحواشي، التحويل `ح`، المعلقات/الموقوفات، و3 عينات قصيرة جداً للأنماط الشاذة).
2. **الخطوة `2B` (بناء محلل الكتاب المنفرد):**
   - أنشئ المحلل النظيف في `scripts/pipeline/parsers/p_{BOOK_ID}_{SLUG}.py` وارثاً من `BaseBookParser` (أو القالب المشترك لموجته)، مع تسجيله في `book_gate_runner.py`.
   - طبّق جميع القواعد الخاصة بهذه الطبعة المذكورة في `05_14_books_roadmap.md`.
3. **الخطوة `2C` (التشغيل + التكرار الداخلي المتشدد + بوابات الاعتماد):**
   - شغّل: `py -m scripts.pipeline.book_gate_runner --book {BOOK_ID}`.
   - اقرأ التقرير الصغير الناتج `project_context/book_reports/{RANK}_{BOOK_ID}_{SLUG}_report.md` (بطاقة الدرجات + الـ 30 عينة مراجعة).
   - **حلقة التحسين (`Self-Audit Loop`):** إذا لم يجتز الكتاب بوابات الاعتماد الـ 6 (نسبة التغطية `±3%`، صفر HTML متبقٍ، استخلاص الصحابي `>= 95%`، استخلاص الحكم `>= 95%` للكتب المحققة، صفر حذف خاطئ في عينة `_dropped.jsonl`، وصفر دمج خاطئ في عينة `internal_takhrij`) ← عدّل `p_{BOOK_ID}_{SLUG}.py` وأعد التشغيل حتى يجتاز جميع البوابات!
4. **تحديث سجل التتبع:** ضع علامة `[x]` و`✅ CERTIFIED` أمام الكتاب `{BOOK_ID}` في @[project_context/O&A/05_14_books_roadmap.md] واعرض لي ملخص بطاقة الدرجات النهائية + أبرز 3 عينات سليمة و3 عينات مدمجة/معزولة.
````

---

## القالب 2: برومبت المرحلة 3 العالمية (`Stage B` — يُشغَّل مرة واحدة بعد اعتماد الكتب الـ 14 كلها)

````markdown
## المهمة: تنفيذ المرحلة 3 العالمية (`Stage B`) — الدمج عبر الـ 14 كتاباً المعتمدة وبناء `data/sunnah.db`

### 1. السياق والملفات المرجعية
جميع الكتب الـ 14 قد اجتازت `Stage A` وموجودة معتمدةً في `data/staged/*.jsonl`. اقرأ هذه الملفات المرجعية أولاً:
1. @[project_context/O&A/04_per_book_plan.md]
2. @[project_context/O&A/03_مراجعة_منطقية_وهندسية_للمرحلة_3_والتعديلات_المقترحة.md]
3. @[project_context/02_DATABASE_SCHEMA_AND_PIPELINE.md]
4. @[project_context/05_VERIFICATION_AND_ACCEPTANCE_GATES.md]
5. @[project_context/lower_level_planning/06_TEST_SUITE_AND_EXECUTION_RUNBOOK.md]

### 2. قيود صارمة
- **يُحظر** قراءة ملفات `data/raw/*.json` أو `data/staged/*.jsonl` بأداة `read_file`.
- اعتمد حصرياً على الملفات المعتمدة داخل `data/staged/` (لا تعيد تنفيذ المرحلة 2).

### 3. المطلوب تنفيذه في `scripts/pipeline/global_merge_and_build.py`
1. **توريث الأحكام ومصالحة المختلف فيه وإنقاذ المتون:**
   - توريث الحكم لـ `unknown` (النسائي `829`، المطالب `22804`، بلاغات الموطأ `1699`) من نظائرها المحكومة عبر الكتب الـ 14.
   - مصالحة التعارضات إلى `mukhtalaf` مع تقييد `grade_weakened_by` بـ **3 علماء بحد أقصى** وفق ترتيب الأولوية.
   - فحص `*_dropped.jsonl` لإنقاذ أي متن صحّ من طريق آخر (دون إدخال الإسناد الضعيف كصف مستقل)، وتحويل ما ثبت ضعفه/وضعه إجماعاً إلى جدول `dropped_hadiths`.
2. **حذف `is_ahmad_only` في مجمع الزوائد (`61`):** بالمطابقة الفعلية مع `08_25794_ahmad.jsonl` وترحيل حكم الهيثمي كإفادة إضافية.
3. **الدمج العالمي المتشدد + ربط الزيادات بـ `cluster_id`:**
   - `Merge` صارم (`Jaccard/token_sort_ratio >= 0.88` و`length_ratio >= 0.80`) ← صف واحد بأعلى `representative_score` + طيّ بقية الكتب (مع `internal_takhrij`) داخل `takhrij_other_sources`.
   - `Subset-Superset` (`overlap/short >= 0.90` و`length_ratio < 0.80`) ← إبقاء الأتم لفظاً وطيّ المختصر بوسم `(مختصر)`.
   - الروايات ذات الزيادات المستقلة (`0.55 <= similarity < 0.88` و`>= 8` كلمات دلالية جديدة) ← ربطها بنفس `cluster_id` (بدون تقطيع `difflib` المشوّه).
4. **بناء `data/sunnah.db` الذرّي (`WAL + FTS5`)** مع جدول `dropped_hadiths` غير المفهرس، ثم إنشاء وتشغيل `tests/test_db_gates.py` والتحقق من اجتياز **جميع البوابات الذهبية (`0 failed`)**، وحفظ التقرير العالمي الختامي في `project_context/book_reports/15_GLOBAL_DB_BUILD_REPORT.md`.
````
