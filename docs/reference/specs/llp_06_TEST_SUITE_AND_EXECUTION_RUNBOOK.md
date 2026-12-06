# المواصفة 06: الاختبارات الآلية ودليل التشغيل المتسلسل بـ `py` (`Tests & Execution Runbook — محدّثة بعد Stage B4`)

> **المرجع الأعلى:** [`05_VERIFICATION_AND_ACCEPTANCE_GATES.md`](../05_VERIFICATION_AND_ACCEPTANCE_GATES.md)  
> **الحالة:** `tests/test_unit_rules.py` (**`47 / 47 OK`**) و`tests/test_db_gates.py` (**`4 / 4 OK`**) و`tests/test_cli_and_templates.py` (**`6 / 6 OK`**) مبنية ومعتمدة بالكامل (**`57 / 57 OK`**، `0 warnings`).

---

## 1. حزم الاختبارات الآلية (`py -m unittest`)

| ملف الاختبار | النطاق | الحالة الحالية |
|---|---|---|
| [`tests/test_unit_rules.py`](../../tests/test_unit_rules.py) | قواعد التطبيع وفصل الإسناد + اختبارات المحلّلات الـ 14 والملفات المعتمدة (`Stage A`) + قواعد وبوابات `B0`, `B1`, `B2`, `B3` | ✅ **`47 / 47 OK`** |
| [`tests/test_db_gates.py`](../../tests/test_db_gates.py) | البوابات الذهبية 1–4 على قاعدة `data/sunnah.db` الحقيقية (تزامن `16` قارئاً `WAL`، النظافة وعزل `dropped_hadiths`، القواعد العلمية، الحالات الذهبية) | ✅ **`4 / 4 OK`** |
| [`tests/test_cli_and_templates.py`](../../tests/test_cli_and_templates.py) | اختبار آلي سريع لجميع أوامر `scripts/sunnah_cli.py` و`dorar_check.py` وتوليد `MD + JSON + HTML` + التحقق من المهارات الثلاث والقوالب الستة و`GEMINI.md` | ✅ **`6 / 6 OK`** |

---

## 2. دليل التشغيل المتسلسل الفعلي بـ `py` (`Actual Execution Runbook`)

| المرحلة | الأمر المباشر (PowerShell) | الحالة |
|---|---|:-:|
| **1. تحميل الكتب الـ 14** *(مرة واحدة)* | `py -m scripts.pipeline.download_books` | ✅ مكتملة |
| **2. تحليل واعتماد كتاب منفرد (`Stage A`)** | `py -m scripts.pipeline.book_gate_runner --book <turath_id>` | ✅ مكتملة (`14/14`) |
| **3. تنقية القرابة (`B0`) والمعايرة (`B1`)** | `py -m scripts.pipeline.resolve_kinship_sahabi` ثم `py -m scripts.diagnostics.inspect_stage_b_preflight` | ✅ مكتملة |
| **4. بناء `data/sunnah.db` بالكامل (`B2 → B3 → B4`)** | `py -m scripts.pipeline.global_merge_and_build --full` *(أو `--from-checkpoints` في `~5s`)* | ✅ مكتملة |
| **5. تشغيل جميع الاختبارات (`57` اختباراً)** | `py -m unittest -v tests.test_cli_and_templates tests.test_db_gates tests.test_unit_rules` | ✅ **`57 / 57 OK`** |
| **6. الاستعلام والتصدير (`Phase 4a`)** | `py scripts/sunnah_cli.py stats` / `search` / `cluster` / `batch-extract` / `compile` / `audit` | ✅ مكتملة |
| **7. المهارات والقوالب والقواعد (`Phase 4b`)** | `.agents/skills/` (3 مهارات) + `templates/` (6 قوالب) + `.agents/rules/GEMINI.md` | ✅ مكتملة |
