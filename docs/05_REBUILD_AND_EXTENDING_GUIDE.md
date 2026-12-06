# دليل إعادة البناء من الصفر والتوسيع للمطورين (`Rebuild & Extending Guide`)

هذا الدليل موجّه للمطور أو الباحث التقني الذي يريد **إعادة بناء `data/sunnah.db` بالكامل من المصادر الخام**، أو **تعديل محلّل كتاب معيّن**، أو **إضافة كتاب جديد (رقم 15)** إلى المنظومة مع الحفاظ على جميع البوابات العلمية والبرمجية.

---

## 1. المتطلبات التقنية لبيئة البناء

| المكوّن | المطلوب للتشغيل اليومي (`CLI`) | المطلوب لإعادة بناء `data/sunnah.db` |
| --- | --- | --- |
| **Python** | `Python 3.11+` (`py` — مُختبَر على `3.13.7`) مع `sqlite3` داعم لـ `FTS5` | نفسه (`3.13.7`) |
| **المكتبات الخارجية** | **لا شيء (`stdlib` فقط)** | `rapidfuzz` (`3.13.0` — للمطابقة والدمج في `local_dedupe` و`global_grading` و`global_dedupe`) |
| **المساحة القرصية** | `~200 MB` (`data/sunnah.db` فقط) | `~900 MB` (`data/raw` + `staged` + `stage_b` + `sunnah.db`) |

---

## 2. مسار إعادة البناء الكامل من الصفر (`From Scratch Rebuild`)

نفّذ الأوامر التالية من جذر المشروع في PowerShell بالترتيب:

### الخطوة 1: تحميل الكتب الـ 14 الخام (مرة واحدة فقط)
```powershell
py -m scripts.pipeline.download_books
```
- يقرأ قائمة الكتب المعتمدة من [`docs/corpus_manifest.json`](./corpus_manifest.json) ويحمّل ملفات `turath.io` إلى `data/raw/{book_id}.json` و`*.meta.json`.

### الخطوة 2: تشغيل محلّلات `Stage A` واعتماد كل كتاب (أو كتاب واحد معدَّل)
```powershell
# لتشغيل واعتماد كتاب معيّن (مثال: صحيح البخاري 1681 أو مسند أحمد 25794)
py -m scripts.pipeline.book_gate_runner --book 1681
py -m scripts.pipeline.book_gate_runner --book 25794

# أو تشغيل الكتب الـ 14 جميعها تباعاً:
foreach ($id in 1681,1727,117359,1363,829,98138,1699,25794,21795,61,22804,14440,1200,1446) {
    py -m scripts.pipeline.book_gate_runner --book $id
}
```
- يُنتج لكل كتاب: `data/staged/{rank:02d}_{book_id}_{slug}.jsonl` + `*_dropped.jsonl` + تقرير الاعتماد في `docs/reports/`.

### الخطوة 3: الخطوة التمهيدية `B0` والمعايرة `B1`
```powershell
# حل صلات القرابة المجرّدة (أبيه/جده/عمه...) + استكمال تنقية البخاري -> docs/reports/00_b0_prep_report.md
py -m scripts.pipeline.resolve_kinship_sahabi

# فحص المعايرة العالمية قبل الدمج -> docs/reports/15a_stage_b_preflight.md
py -m scripts.pipeline.diagnostics.inspect_stage_b_preflight
```

### الخطوة 4: تشغيل `Stage B` وبناء `data/sunnah.db` ذرّياً (`B2 → B3 → B4`)
```powershell
# تشغيل Stage B بالكامل (B2 الأحكام -> B3 الدمج والعنقدة -> B4 بناء data/sunnah.db والتقرير)
py -m scripts.pipeline.global_merge_and_build --full

# أو إعادة بناء data/sunnah.db فقط من نقاط حفظ data/stage_b/ في ~5 ثوانٍ:
py -m scripts.pipeline.global_merge_and_build --from-checkpoints
```
- يكتب البناء في ملف مؤقت `data/sunnah.db.building` ثم يفحص `PRAGMA integrity_check = ok` و`WAL` قبل استبدال `data/sunnah.db` ذرّياً، ويُحدّث تقرير البناء العالمي [`docs/reports/15_GLOBAL_DB_BUILD_REPORT.md`](./reports/15_GLOBAL_DB_BUILD_REPORT.md).

### الخطوة 5: تشغيل حزم الاختبارات الآلية الـ 57
```powershell
# جميع الاختبارات الثلاثة كاملة
py -m unittest -v tests.test_cli_and_templates tests.test_db_gates tests.test_unit_rules

# اختبارات المستخدم السريعة (تعمل بـ data/sunnah.db وحده دون الحاجة لـ data/staged/)
py -m unittest -v tests.test_cli_and_templates tests.test_db_gates
```

---

## 3. دور سكربتات التشخيص والمعايرة (`scripts/pipeline/diagnostics/`)

حُفظت جميع سكربتات المعايرة الـ 17 داخل [`../scripts/pipeline/diagnostics/`](../scripts/pipeline/diagnostics/) لتكون مرجعاً عملياً لكيفية فحص البنية الخام لأي كتاب قبل كتابة محلّله:
- `inspect_1681_bukhari.py` / `inspect_bukhari_1681.py` / `export_1681_audit.py`: فحص وسوم البخاري وتوليد عارض تدقيق الـ 392 حالة شبه متطابقة.
- `inspect_1727_muslim.py` .. `inspect_1446_ibn_khuzaymah.py`: سكربتات فحص البنية الخام والحواشي للكتب من `02` إلى `14` (مخرجاتها المقروءة محفوظة في [`docs/reports/structure/`](./reports/README.md)).
- `inspect_stage_b_preflight.py`: فحص تكرار الشنغلز وصلات القرابة والحالات الذهبية قبل تشغيل `B2/B3`.

---

## 4. كيف تضيف كتاباً جديداً (رقم 15) أو تعدّل محلّلاً قائماً؟

اتّبع نفس المنهجية المرحلية التي أثبتت نجاحها في الكتب الـ 14 (انظر القالب المرجعي [`docs/reference/decisions_and_prompts/06_book_prompt.md`](./reference/decisions_and_prompts/06_book_prompt.md)):

1. **إضافة بيانات الكتاب في [`docs/corpus_manifest.json`](./corpus_manifest.json):** حدّد `book_id` على `turath.io`، و`slug`، و`tier` (`1/2/3`)، و`authority_weight`، واسم الكتاب والطبعة والعدد المتوقع للأحاديث.
2. **تحميل الكتاب وفحص بنيته الخام:** شغّل `download_books.py` ثم اكتب سكربت معايرة سريع في `scripts/pipeline/diagnostics/inspect_<id>_<slug>.py` لفحص صيغ الترقيم والحواشي والأسانيد والأحكام وتوليد تقرير بنية في `docs/reports/structure/`.
3. **بناء المحلّل المخصّص:** أنشئ `scripts/pipeline/parsers/p_<id>_<slug>.py` مستفيداً من دوال `common_arabic.py` و`base_parser.py`، وسجّله في `scripts/pipeline/parsers/__init__.py` و`book_gate_runner.py`.
4. **إضافة اختبار وحدات واعتماده عبر البوابات الـ 6:** أضف اختبارات للكتاب في `tests/test_unit_rules.py` وشغّل `py -m scripts.pipeline.book_gate_runner --book <id>` حتى يجتاز البوابات الـ 6 (`Coverage`, `Zero Markup Leak`, `Isnad & Sahabi`, `Grading`, `Local Dedupe`, `Clean Matn`).
5. **إعادة تشغيل `Stage B` الكامل والتحقق من البوابات الذهبية:** نفّذ `resolve_kinship_sahabi` ثم `global_merge_and_build --full` ثم حزم الاختبارات الكاملة للتأكد من `0` مخالفة لحصانة الصحيحين والرفع والوقف والحالات الذهبية.
