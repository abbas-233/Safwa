# بوابة التوثيق الهندسي والعلمي لمشروع صَفوة (`Safwa` — `docs/`)

مرحباً بك في التوثيق المرجعي الكامل لمشروع **«محرك البحث العلمي في السنة النبوية»**.  
صُمّم هذا المجلد ليخدم جمهورين متكاملين بوضوح ودون تشويش:
- **الباحث الشرعي والحديثي:** الذي يريد فهم المنهج العلمي، لماذا اختيرت الكتب الـ 14 وطبعاتها، كيف عولجت الأحكام والمختلف فيه والرفع والوقف، ومدى موثوقية النتائج.
- **المطور والمهندس:** الذي يريد تتبّع رحلة البناء، وفهم **لماذا اعتمدنا كل قرار ورفضنا بديله (`ADR`)**، والاطلاع على المخطط الكامل لإعادة بناء قاعدة البيانات أو توسيعها بكتب جديدة.

> **إذا كنت تبحث فقط عن كيفية استخدام النظام يومياً (أوامر البحث، SQL، وبرومبتات الذكاء الاصطناعي):** ابدأ من [`../README.md`](../README.md) ثم الدليل التشغيلي [`../HOW_TO_USE.md`](../HOW_TO_USE.md).

---

## مسارات القراءة السريعة

### مسار الباحث الشرعي (`Scholarly Track`)
1. [`01_PROJECT_JOURNEY_AND_DECISIONS.md`](./01_PROJECT_JOURNEY_AND_DECISIONS.md) — قصة المشروع وأهم القرارات العلمية والهندسية ولماذا اعتُمِدت.
2. [`02_SCHOLARLY_METHODOLOGY.md`](./02_SCHOLARLY_METHODOLOGY.md) — المنهج الحديثي التفصيلي: الطبقات، الأحكام، المختلف فيه، حصانة الصحيحين، الحجر الصحي، والعناقيد.
3. [`03_CORPUS_AND_14_BOOKS_REPORT.md`](./03_CORPUS_AND_14_BOOKS_REPORT.md) — دليل الكتب الـ 14 وطبعاتها وتحديات تحليل كل كتاب وأرقامه المعتمدة.
4. [`06_QUALITY_AND_ACCEPTANCE_REPORT.md`](./06_QUALITY_AND_ACCEPTANCE_REPORT.md) — تقرير الجودة النهائي والحالات الذهبية المختبَرة.

### مسار المطور وإعادة البناء (`Developer & Rebuild Track`)
1. [`01_PROJECT_JOURNEY_AND_DECISIONS.md`](./01_PROJECT_JOURNEY_AND_DECISIONS.md) — سجل القرارات المعمارية (`ADR-01` حتى `ADR-11`).
2. [`04_ARCHITECTURE_AND_SCHEMA.md`](./04_ARCHITECTURE_AND_SCHEMA.md) — المعمارية النهائية، الـ `DDL` الموحّد، خط أنابيب `Stage A → Stage B0..B4`، ومعمارية `CLI + Skills`.
3. [`05_REBUILD_AND_EXTENDING_GUIDE.md`](./05_REBUILD_AND_EXTENDING_GUIDE.md) — دليل إعادة البناء من الصفر خطوة بخطوة، واستخدام `scripts/pipeline/diagnostics/`، وكيفية إضافة كتاب جديد.
4. [`06_QUALITY_AND_ACCEPTANCE_REPORT.md`](./06_QUALITY_AND_ACCEPTANCE_REPORT.md) — نتائج البوابات الخمس وحزم الاختبارات الـ 57.

---

## فهرس محتويات `docs/`

| المسار | الدور والمحتوى |
| --- | --- |
| [`01_PROJECT_JOURNEY_AND_DECISIONS.md`](./01_PROJECT_JOURNEY_AND_DECISIONS.md) | **رحلة المشروع وسجل القرارات (`ADR`):** التسلسل الزمني ولماذا قبلنا كل خيار ورفضنا بديله. |
| [`02_SCHOLARLY_METHODOLOGY.md`](./02_SCHOLARLY_METHODOLOGY.md) | **المنهج العلمي والضوابط الحديثية:** الطبقات الـ 3، الدرجات الأربع + الحجر الصحي، `takhrij_other_sources`، و`cluster_id`. |
| [`03_CORPUS_AND_14_BOOKS_REPORT.md`](./03_CORPUS_AND_14_BOOKS_REPORT.md) | **دليل الكتب الـ 14 وتحديات تحليلها:** جدول الطبعات والأرقام وتفصيل معالجة كل كتاب على حدة. |
| [`04_ARCHITECTURE_AND_SCHEMA.md`](./04_ARCHITECTURE_AND_SCHEMA.md) | **المعمارية والمخطط الموحّد (`SQLite DDL`):** هيكل القاعدة وخط الأنابيب والواجهات البرمجية. |
| [`05_REBUILD_AND_EXTENDING_GUIDE.md`](./05_REBUILD_AND_EXTENDING_GUIDE.md) | **دليل إعادة البناء والتوسيع:** الأوامر الكاملة لإعادة بناء `data/sunnah.db` وإضافة كتب جديدة. |
| [`06_QUALITY_AND_ACCEPTANCE_REPORT.md`](./06_QUALITY_AND_ACCEPTANCE_REPORT.md) | **تقرير الجودة وبوابات القبول (1–5):** الأرقام الختامية والحالات الذهبية والاختبارات الآلية. |
| [`corpus_manifest.json`](./corpus_manifest.json) | **قائمة الكتب الـ 14 المعتمدة (`JSON`):** المرجع البرمجي الرسمي الذي يقرؤه `scripts/pipeline/common_models.py`. |
| [`reports/`](./reports/README.md) | **تقارير الاعتماد الفردية (`34` تقريراً):** التقارير المعتمدة للكتب الـ 14 + تقارير `B0` و`B1–B4` + تقارير معايرة البنية `reports/structure/`. |
| [`reference/`](./reference/README.md) | **السجلات المرجعية الأصلية (`22` ملفاً):** أسئلة وأجوبة التصميم (`O&A`)، وخرائط الطريق، وبرومبتات البناء، والمواصفات الفنية الأصلية محفوظةً للرجوع والتدقيق. |
