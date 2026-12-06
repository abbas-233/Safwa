# قوالب البرومبت الجاهزة للتشغيل للمرحلة العالمية `Stage B` (`B0` إلى `B4`)

> **قاعدة ذهبية لتوفير الكوتا وضمان أعلى دقة:** نفّذ كل خطوة (`B0`، `B1`، `B2`، `B3`، `B4`) في **محادثة جديدة نظيفة** (أو بعد `/compact`) بنسخ القالب المطابق لها أدناه. جميع القوالب محصّنة ضد حرق التوكنز ومبنية على القرارات الخمسة المعتمدة في [`07_stage_b_breakdown_plan.md`](./07_stage_b_breakdown_plan.md) وبوابات الاعتماد في [`08_stage_b_roadmap.md`](./08_stage_b_roadmap.md).

---

## القالب `B0`: التنقية التمهيدية (`حل 3,444 صلة قرابة + استكمال تنقية البخاري`)

````markdown
/goal تنفيذ الخطوة التمهيدية `B0` من المرحلة العالمية `Stage B` — حل صلات القرابة المجرّدة للصحابة (`3,444`) واستكمال تنقية صحيح البخاري (`1681`)

### 1. السياق والملفات المرجعية (اقرأ هذه الملفات الصغيرة فقط)
1. @[project_context/O&A/07_stage_b_breakdown_plan.md]
2. القسم الخاص بالخطوة `B0` في @[project_context/O&A/08_stage_b_roadmap.md]
3. @[scripts/pipeline/parsers/p_1681_bukhari.py]
4. @[scripts/pipeline/book_gate_runner.py]
5. @[scripts/pipeline/common_arabic.py]
6. @[scripts/pipeline/common_models.py]

### 2. قيود صارمة لمنع حرق التوكنز
1. **يُحظر حظراً قاطعاً** استخدام `read_file` على أي ملف داخل `data/raw/*.json` أو `data/staged/*.jsonl` أو طباعة نصوص الأحاديث كاملة في الطرفية (`stdout < 60` سطراً).
2. **يُحظر** إجراء أي بحث ويب (`search_web`).
3. نستخدم `py` (Python 3.13) فقط. لا تبدأ الخطوة `B1` أو بناء `data/sunnah.db`؛ مهمتك تنتهي باعتماد `B0` فقط.

### 3. المطلوب تنفيذه بدقة
1. **استكمال تنقية صحيح البخاري (`01_1681`) في `scripts/pipeline/parsers/p_1681_bukhari.py`:**
   - إصلاح حالة تسرّب الإسناد الحقيقية الوحيدة (`#7102`).
   - طيّ الإحالات المختصرة الـ `5` بلا متن (مثل `#99 (م)`) داخل `internal_takhrij` للحديث السابق.
   - تقليص حالات `sahabi_name` الفارغة (`59` حالة) عبر وراثة السابق في حالات العطف (`وقالت:` / `وبإسناده` / `وعنه`) واستخراج الصحابي من مطلع المتن (مثل `#330`).
   - تحويل معلقات **صيغة التمريض** في البخاري (`"صيغة التمريض" in grade_note_ar`) من `grade_tier = "sahih"` إلى `grade_tier = "unknown"` لترث حكمها الحقيقي في `B2` (مع بقاء معلقات الجزم والمسند `sahih`، وضبط استثنائها الصريح في `book_gate_runner.py` لبقاء البوابة 4 ناجحة).
   - إعادة تشغيل `py -m scripts.pipeline.book_gate_runner --book 1681` والتأكد من `6/6 ✅ CERTIFIED`.
2. **إنشاء وتشغيل `scripts/pipeline/resolve_kinship_sahabi.py` لحل `3,444` صلة قرابة مجرّدة (`أبيه / جده / عمه / أمه / أمها / جدته...`) عبر الكتب الـ 11:**
   - **الطبقة 1 (مسند أحمد `25794`):** استخراج اسم الصحابي من العقدة الأخيرة (`leaf`) في `chapter_ar` (`مسند <صحابي>`) مع استبعاد العناوين الجماعية/الإقليمية (`الأنصار، القبائل، النساء، المكثرين، العشرة، الشاميين، الكوفيين، البصريين، المكيين، المدنيين...`) حتى لو وردت في العقدة الأم.
   - **الطبقة 2 (الاستقراء من السند الخام في `data/raw/{id}.json` + جدول أنساب معياري `CANONICAL_KINSHIP_MAP`):** استخراج الراوي السابق مباشرةً لصلة القرابة من النص الخام في الذاكرة (كما في الموطأ وموارد الظمآن والمستدرك) وتعيين اسم الصحابي الصريح من نسبه أو من الجدول المعياري (`سالم ← عبد الله بن عمر`، `أبو بردة ← أبو موسى الأشعري`، `عمرو بن شعيب عن أبيه عن جده ← عبد الله بن عمرو بن العاص`، `بهز بن حكيم ← معاوية بن حيدة`، `هشام بن عروة ← عروة بن الزبير`، `عروة عن خالته ← عائشة`، `عبد الله بن بريدة ← بريدة بن الحصيب`... إلخ).
   - **الطبقة 3 (ما تعذر نسبه بدقة):** حفظ الصيغة التوضيحية المنسوبة (`أبيه (والد <اسم الابن>)`) بدل كلمة `أبيه` المبهمة (لترث لاحقاً في `B3` عند التطابق عبر الكتب).
   - تحديث ملفات `data/staged/*.jsonl` المعدَّلة ذرّياً (مع إبقاء عدد الأسطر متطابقاً 100% مع تقاريرها) وإصدار تقرير `project_context/book_reports/00_b0_prep_report.md` بجدول قبل/بعد + 20 عينة محلولة عشوائياً للتدقيق الجنائي.
3. **حلقة التحقق والاختبارات (`Self-Audit Loop`):**
   - التحقق من بوابات `B0` الأربع في `08_stage_b_roadmap.md` (`KinOnly < 350` أي `>= 90%` محلول مع `0` نسب خاطئ في الـ 20 عينة؛ `isnad_leak` الحقيقي في البخاري `= 0`؛ `EmptySah` في البخاري `< 10`؛ معلقات التمريض `= unknown`).
   - إضافة اختبارات وحدة في `tests/test_unit_rules.py` وتشغيل `py -m unittest -v tests.test_unit_rules` (`0 failed`).
   - تحديث صف `B0` في @[project_context/O&A/08_stage_b_roadmap.md] إلى `✅ CERTIFIED` وعرض ملخص رقمي مقتضب بالنتائج.
````

---

## القالب `B1`: تثبيت العقد والمخطط والمعايرة العالمية (`Schema Lock & Preflight`)

````markdown
/goal تنفيذ الخطوة `B1` من المرحلة العالمية `Stage B` — تثبيت المخطط الموحّد (`DDL`) وتحديث العقود البرمجية وإصدار تقرير المعايرة العالمية

### 1. السياق والملفات المرجعية (اقرأ هذه الملفات الصغيرة فقط)
1. @[project_context/O&A/07_stage_b_breakdown_plan.md]
2. القسم الخاص بالخطوة `B1` في @[project_context/O&A/08_stage_b_roadmap.md]
3. @[project_context/02_DATABASE_SCHEMA_AND_PIPELINE.md]
4. @[project_context/lower_level_planning/04_ENGINE_MCP_AND_CLI_SPEC.md]
5. @[scripts/pipeline/common_models.py]
6. @[.gitignore]
7. @[project_context/book_reports/00_b0_prep_report.md]

### 2. قيود صارمة لمنع حرق التوكنز
1. **يُحظر** استخدام `read_file` على أي ملف داخل `data/raw/*.json` أو `data/staged/*.jsonl`.
2. **يُحظر** إجراء أي بحث ويب (`search_web`).
3. لا تبدأ كتابة `global_grading.py` (`B2`) أو بناء `sunnah.db`؛ مهمتك تنتهي باعتماد `B1` فقط.

### 3. المطلوب تنفيذه بدقة
1. **توحيد وثيقة المخطط @[project_context/02_DATABASE_SCHEMA_AND_PIPELINE.md]:**
   - تحديث الـ `DDL` بالنسخة النهائية الموحّدة المعتمدة في `07_stage_b_breakdown_plan.md` (`books` مع `citation_count`، `hadiths` مع `cluster_id` و`idx_hadiths_cluster`، `hadiths_fts`، `dropped_hadiths` غير المفهرس مع `rescued_into_hadith_id`، `dorar_cache`، `build_metadata`) مع الإشارة إلى خط الأنابيب المحدّث (`Stage A → Stage B`).
2. **تحديث @[scripts/pipeline/common_models.py] و@[.gitignore]:**
   - إضافة `STAGE_B_DIR = DATA_DIR / "stage_b"` و`DroppedHadithRow` (مع `to_dict`/`from_dict`) وتحديث `FinalHadithRow` لضمان التطابق 100% مع الـ `DDL` الموحّد.
   - إضافة `data/stage_b/` إلى `.gitignore`.
3. **إنشاء وتشغيل سكربت المعايرة العالمية `scripts/diagnostics/inspect_stage_b_preflight.py`:**
   - يقرأ جميع ملفات `data/staged/*.jsonl` و`*_dropped.jsonl` (بعد `B0`) في الذاكرة ويصدر التقرير `project_context/book_reports/15a_stage_b_preflight.md` شاملاً:
     - الجدول المحدّث للكتب الـ 14 بعد `B0` (`Kept`, `Dropped`, `Unknown`, `Mukhtalaf`, `KinOnly`, `EmptySah`, `Short<4w`).
     - معايرة `GLOBAL_SHINGLE_MAX_DF` (`600` مقابل `800`) وزمن الفهرسة وعدد الأزواج المرشحة.
     - توثيق الأرقام الدقيقة **للحالات الذهبية الحقيقية** في `data/staged/` (أرقام حديث التسبيح في البخاري ومسلم، وأرقام لحوم الإبل ومباركها في مسلم وأبي داود ومسند أحمد ط الرسالة وابن ماجه والترمذي، و5 أمثلة حقيقية لتعارض `marfu` مقابل `mawquf`، و5 أمثلة لتطابق `tier=3` مع `tier=1`).
4. **التحقق والاعتماد:**
   - تشغيل `py -m unittest -v tests.test_unit_rules` (`0 failed`).
   - التحقق من بوابات `B1` الأربع في `08_stage_b_roadmap.md` وتحديث صف `B1` إلى `✅ CERTIFIED` في @[project_context/O&A/08_stage_b_roadmap.md].
````

---

## القالب `B2`: محرك الأحكام والتوريث وحصانة الصحيحين والإنقاذ (`scripts/pipeline/global_grading.py`)

````markdown
/goal تنفيذ الخطوة `B2` من المرحلة العالمية `Stage B` — بناء وتشغيل وتدقيق محرك الأحكام والتوريث والإنقاذ (`scripts/pipeline/global_grading.py`)

### 1. السياق والملفات المرجعية (اقرأ هذه الملفات الصغيرة فقط)
1. @[project_context/O&A/07_stage_b_breakdown_plan.md]
2. القسم الخاص بالخطوة `B2` في @[project_context/O&A/08_stage_b_roadmap.md]
3. @[project_context/book_reports/15a_stage_b_preflight.md]
4. @[scripts/pipeline/common_models.py]
5. @[scripts/pipeline/common_arabic.py]
6. @[scripts/pipeline/local_dedupe.py]

### 2. قيود صارمة لمنع حرق التوكنز
1. **يُحظر** استخدام `read_file` على `data/raw/*.json` أو `data/staged/*.jsonl` أو `data/stage_b/*.jsonl`.
2. **يُحظر** إجراء أي بحث ويب (`search_web`).
3. لا تقم بالدمج النهائي (`B3`) أو بناء `sunnah.db` (`B4`) في هذه الجلسة؛ مهمتك تنتهي باعتماد نقطتي الحفظ `data/stage_b/b2_graded.jsonl` و`data/stage_b/b2_quarantine.jsonl` وتقرير التدقيق `15b_stage_b_grading_report.md`.

### 3. المطلوب تنفيذه بدقة في `scripts/pipeline/global_grading.py`
1. **فهرسة سريعة عبر الـ 14 كتاباً** (`matn_hash` + `3-gram` بـ `GLOBAL_SHINGLE_MAX_DF` المعايَر في `B1` + استخدام `rapidfuzz` إن وُجدت مع احتياطي `difflib`).
2. **معالجة `is_ahmad_only_in_majma` (`1,267` مقبولاً في `10_61`) وفق القرار #5:**
   - مطابقتها مع `25794` المقبول ← وسمها للطيّ في مسند أحمد مع ترحيل حكم الهيثمي.
   - مطابقتها مع `25794` المعزول (`dropped`) ← **إنقاذها كـ `mukhtalaf`** (مصحّح: الهيثمي بموطنه في مجمع الزوائد، مضعّف: الأرنؤوط بموطنه في مسند أحمد).
   - ما لم يجد تطابقاً (بسبب اختصار الهيثمي) ← يبقى مقبولاً محفوظاً بلا حذف.
3. **إنقاذ المتون من الحجر الصحي (`*_dropped.jsonl`):**
   - وسم أي سجل معزول صحّ أو حَسُن متنه في كتاب آخر بـ `rescued_by_matn_hash` دون إدخال السند الضعيف كصف مستقل في `b2_graded.jsonl`.
4. **قاعدة «حصانة الصحيحين» (القرار #3) + مصالحة `mukhtalaf` (`MAX_WEAKENERS = 3`):**
   - أي متن مسند مرفوع/قدسي في البخاري (`1681`) أو مسلم (`1727`) يبقى **`sahih` قطعاً** ولا ينزل أبداً إلى `mukhtalaf` بسبب تضعيف طريق آخر.
   - في غير الصحيحين: عند وجود مصحّح/محسّن واحد على الأقل مع مضعّف واحد أو أكثر ← `mukhtalaf` مع حصر `grade_weakened_list` في **أهم 1 إلى 3 مضعّفين بحد أقصى** حسب سلم الأولوية (`الذهبي ← الأرنؤوط ← الألباني ← ابن حجر ← الدارقطني/أبو حاتم/البخاري/أحمد ← الهيثمي ← الأعظمي ← حسين سليم أسد`).
5. **توريث الحكم لـ `unknown` (القرار #2 + حاجز الأمان السندي):**
   - توريث الحكم المقبول من النظائر المحكومة عبر الكتب الـ 14 مع توثيق المصدر في `grade_note_ar`.
   - **حاجز الأمان السندي:** إذا طابق سجل `unknown` سجلاً في `dropped` فقط: لا يُسقط عند تضعيف الإسناد (بل يبقى `unknown` مع تنبيه للمراجعة في `grade_note_ar`)؛ ولا يُنقل للحجر الصحي إلا عند مطابقة صارمة (`>= 0.88` و`len >= 0.80` وتوافق الصحابي) لحكم **وضع صريح على المتن** مع غياب أي مصحّح في الـ 14 كتاباً.
   - ما بقي `unknown` يبقى في `b2_graded.jsonl` بوسم `unknown`.
6. **المخرجات وحلقة التدقيق (`Self-Audit Loop`):**
   - كتابة `data/stage_b/b2_graded.jsonl` و`data/stage_b/b2_quarantine.jsonl` (بكتابة ذرّية).
   - توليد تقرير التدقيق `project_context/book_reports/15b_stage_b_grading_report.md` (جدول التوزيع قبل/بعد لكل كتاب + **40 عينة تدقيق**: 10 مُورَّثة + 10 مُنقَذة من `is_ahmad_only` إلى `mukhtalaf` + 10 مُنقَذة من الحجر الصحي + 10 باقية في `b2_quarantine.jsonl` + عينات `inherited_mawdu_matn` إن وُجدت).
   - قراءة التقرير الصغير ومراجعة العينات الـ 40، والتحقق من اجتياز **جميع بوابات `B2` الست** في `08_stage_b_roadmap.md`، ثم إضافة اختبارات وحدة في `tests/test_unit_rules.py` وتشغيلها (`0 failed`) وتحديث صف `B2` في @[project_context/O&A/08_stage_b_roadmap.md] إلى `✅ CERTIFIED`.
````

---

## القالب `B3`: محرك الدمج العالمي والاحتواء والعنقدة (`scripts/pipeline/global_dedupe.py`)

````markdown
/goal تنفيذ الخطوة `B3` من المرحلة العالمية `Stage B` — بناء وتشغيل وتدقيق محرك الدمج العالمي والاحتواء والعنقدة (`scripts/pipeline/global_dedupe.py`)

### 1. السياق والملفات المرجعية (اقرأ هذه الملفات الصغيرة فقط)
1. @[project_context/O&A/07_stage_b_breakdown_plan.md]
2. القسم الخاص بالخطوة `B3` في @[project_context/O&A/08_stage_b_roadmap.md]
3. @[project_context/book_reports/15a_stage_b_preflight.md]
4. @[project_context/book_reports/15b_stage_b_grading_report.md]
5. @[scripts/pipeline/common_models.py]
6. @[scripts/pipeline/local_dedupe.py]
7. @[scripts/pipeline/global_grading.py]

### 2. قيود صارمة لمنع حرق التوكنز
1. **يُحظر** استخدام `read_file` على `data/raw/*.json` أو `data/staged/*.jsonl` أو `data/stage_b/*.jsonl`.
2. **يُحظر** إجراء أي بحث ويب (`search_web`).
3. لا تقم ببناء `data/sunnah.db` (`B4`) الآن؛ مهمتك تنتهي باعتماد `data/stage_b/b3_final_rows.jsonl` وتقرير التدقيق `15c_stage_b_dedupe_report.md`.

### 3. المطلوب تنفيذه بدقة في `scripts/pipeline/global_dedupe.py`
1. **الحواجز الأربعة الإلزامية (`Hard Guardrails`):**
   - **حاجز الرفع والوقف (القرار #4):** منع دمج `marfu`/`qudsi` مع `mawquf` أو `maqtu` (ومنع دمج `mawquf` مع `maqtu`) في `Merge` أو `Subset` — تُربط التعارضات عبر `cluster_id` فقط.
   - **حاجز المتون شديدة القِصر (`< 4` كلمات دلالية):** لا دمج ضبابي إطلاقاً؛ التطابق الحرفي `matn_hash` + نفس النوع + توافق الصحابي فقط.
   - **حاجز منع الانجراف المتعدي (`Transitive Drift Guard`):** التحقق من كل عضو في مكوّن `Union-Find` مقابل الممثّل المختار مباشرة (`sim >= 0.84` و`len_ratio >= 0.78`)؛ وأي شارد يُفصل كصف مستقل مرتبط بنفس `cluster_id`.
   - **حاجز الاحتواء الآمن (`Safe Subset-Superset`):** `containment >= 0.90` و`length_ratio < 0.80` و`short_content_tokens >= 5` ونفس فئة النوع وتوافق الصحابي (أو `shared >= 8` و`uniq_short <= 1`) ← طيّ المختصر داخل `takhrij_other_sources` للأتم بوسم `"relation": "مختصر"`.
2. **الدمج الصارم وترقية الصحابي وطيّ التخريج (`Strict Merge`):**
   - دمج المتطابق (`matn_hash` أو `sim >= 0.88` و`length_ratio >= 0.80` و`shared >= 4` داخل نفس فئة النوع) + طيّ سجلات `is_ahmad_only` الموسومة من `B2`.
   - اختيار الممثّل بـ `global_representative_score` (تقديم الصحيحين والأتم لفظاً والصحابي الصريح) مع الحفاظ التام على **حصانة الصحيحين (القرار #3)**.
   - ترقية اسم الصحابي الصريح من أي عضو مطوي إذا كان الممثّل بلا صحابي صريح.
   - جمع جميع المواضع المطوية + `internal_takhrij` لجميع الأعضاء داخل `takhrij_other_sources` مرتّبةً حسب `tier` و`authority_weight` وبلا تكرار (`Zero Citation Loss`).
3. **العنقدة العالمية (`Global cluster_id: gc_00001...`):**
   - ربط الروايات المتقاربة ذات الزيادات المستقلة (`0.55 <= sim < 0.88` و`shared >= 4`) + تعارضات الرفع والوقف (`marfu/qudsi` مقابل `mawquf/maqtu` بـ `sim >= 0.72` أو `containment >= 0.85`) + بقايا `local_cluster_id` مع فحص تماسك العناقيد الكبيرة (`size > 25`).
4. **المخرجات وحلقة التدقيق (`Self-Audit Loop`):**
   - كتابة `data/stage_b/b3_final_rows.jsonl` (بصيغة `FinalHadithRow` جاهزة لـ `B4`).
   - توليد `project_context/book_reports/15c_stage_b_dedupe_report.md` (جدول التقليص لكل كتاب + فحص `Zero Citation Loss` + **40 عينة تدقيق**: 10 `Strict Merge` + 10 `Subset (مختصر)` + 10 عناقيد `cluster_id` شاملةً 5 زيادات و5 رفع/وقف + 10 أزواج متقاربة رُفِض دمجها + نتائج **الحالات الذهبية**).
   - قراءة التقرير الصغير ومراجعة العينات الـ 40، والتأكد من اجتياز **جميع بوابات `B3` الخمس** في `08_stage_b_roadmap.md`، وإضافة اختبارات وحدة في `tests/test_unit_rules.py` (`0 failed`) وتحديث صف `B3` في @[project_context/O&A/08_stage_b_roadmap.md] إلى `✅ CERTIFIED`.
````

---

## القالب `B4`: البناء الذرّي لـ `data/sunnah.db` + البوابات الذهبية (`global_merge_and_build.py` + `tests/test_db_gates.py`)

````markdown
/goal تنفيذ الخطوة الختامية `B4` من المرحلة العالمية `Stage B` — البناء الذرّي لقاعدة `data/sunnah.db` واجتياز البوابات الذهبية (`tests/test_db_gates.py`)

### 1. السياق والملفات المرجعية (اقرأ هذه الملفات الصغيرة فقط)
1. @[project_context/O&A/07_stage_b_breakdown_plan.md]
2. القسم الخاص بالخطوة `B4` في @[project_context/O&A/08_stage_b_roadmap.md]
3. @[project_context/02_DATABASE_SCHEMA_AND_PIPELINE.md]
4. @[project_context/05_VERIFICATION_AND_ACCEPTANCE_GATES.md]
5. @[project_context/lower_level_planning/06_TEST_SUITE_AND_EXECUTION_RUNBOOK.md]
6. @[project_context/book_reports/15a_stage_b_preflight.md]
7. @[project_context/book_reports/15b_stage_b_grading_report.md]
8. @[project_context/book_reports/15c_stage_b_dedupe_report.md]
9. @[scripts/pipeline/common_models.py]

### 2. قيود صارمة لمنع حرق التوكنز
1. **يُحظر** استخدام `read_file` على `data/raw/*.json` أو `data/staged/*.jsonl` أو `data/stage_b/*.jsonl`.
2. **يُحظر** إجراء أي بحث ويب (`search_web`).
3. نستخدم `py` (Python 3.13 + SQLite 3.50 FTS5 المدمج) فقط. لا تبدأ المرحلة 4 (`sunnah_cli.py` أو المهارات) في هذه الجلسة؛ مهمتك تنتهي باعتماد `data/sunnah.db` ونجاح جميع الاختبارات.

### 3. المطلوب تنفيذه بدقة
1. **بناء `scripts/pipeline/global_merge_and_build.py`:**
   - يدعم `--from-checkpoints` (الافتراضي: يبني من `data/stage_b/b3_final_rows.jsonl` و`b2_quarantine.jsonl`) و`--full` (يشغّل `B2 → B3 → B4` بالكامل).
   - ينفذ الـ `DDL` الموحّد في `data/sunnah.db.building` مع `PRAGMA journal_mode = MEMORY; PRAGMA synchronous = OFF;`.
   - يعبّئ جداول `books` (14 صفاً بحساب `hadith_count` و`citation_count` الدقيقين)، و`hadiths`، و`dropped_hadiths` (مع ربط `rescued_into_hadith_id` عبر `matn_hash`)، و`build_metadata`.
   - يشغّل: `INSERT INTO hadiths_fts(hadiths_fts) VALUES('rebuild');` ← `optimize` ← `ANALYZE;` ← `PRAGMA integrity_check;` ← `PRAGMA journal_mode = WAL;` ← `PRAGMA synchronous = NORMAL;` ← `PRAGMA wal_checkpoint(TRUNCATE);` ← إغلاق الاتصال ← الاستبدال الذرّي `os.replace("data/sunnah.db.building", "data/sunnah.db")`.
2. **إنشاء وتشغيل `tests/test_db_gates.py` (البوابات الذهبية 1–4 على `data/sunnah.db` الحقيقية):**
   - **البوابة 1:** وضع `WAL` + 16 قارئاً متزامناً (`mode=ro`) × 160 استعلام `FTS5` بـ `0` أخطاء قفل ومتوسط زمن `< 50ms`.
   - **البوابة 2:** وجود 14 كتاباً في `books`، شمول مسند أحمد (`hadiths` + `takhrij_other_sources`)، `0` درجات خارج `('sahih','hasan','mukhtalaf','unknown')`، `0` تسرب HTML/سيوطي/سندي/إسناد، فحص ضجيج الرواة (`قتيبة/سفيان/قتادة`)، والتأكد من أن `dropped_hadiths` محفوظ ومنفصل تماماً عن `hadiths_fts`.
   - **البوابة 3:** `mukhtalaf <= 3` مضعّفين، وجود `maqtu` وعزله في الاستعلام الافتراضي، **حصانة الصحيحين** (`0` حديث مرفوع مسند للبخاري/مسلم بدرجة `mukhtalaf`)، و**فصل المرفوع عن الموقوف** مع ربطهما بـ `cluster_id`.
   - **البوابة 4:** الحالات الذهبية المعايرة في `15a_stage_b_preflight.md` (التسبيح دبر الصلاة بزيادة `تمام المائة` بلا تكرار، لحوم الإبل ومباركها بلا 15 نسخة مكررة، طيّ متطابقات المستدرك وابن خزيمة مع الأصول التسعة، وإنقاذ `is_ahmad_only` من مجمع الزوائد كـ `mukhtalaf`).
3. **التقرير الختامي وإغلاق `Stage B`:**
   - تشغيل `py -m unittest -v tests.test_unit_rules` و`py -m unittest -v tests.test_db_gates` والتحقق من **`0 failed`**.
   - توليد التقرير العالمي الختامي **`project_context/book_reports/15_GLOBAL_DB_BUILD_REPORT.md`** (حجم القاعدة، أزمنة الاستعلام، جدول الكتب الـ 14، توزيع الأحكام والأنواع والعناقيد والحجر الصحي، ونتيجة البوابات الـ 4).
   - تحديث صف `B4` في @[project_context/O&A/08_stage_b_roadmap.md] وصف `Stage B` في @[project_context/O&A/05_14_books_roadmap.md] إلى **`✅ CERTIFIED`**.
````
