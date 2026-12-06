---
name: hadith-encyclopedia
description: >-
  Use when the user requests a comprehensive thematic or multi-term Sunnah research
  encyclopedia (dozens or hundreds of hadiths across all 14 books) with optional parallel
  subagents and full MD + JSON + interactive HTML compilation and audit.
---

# مهارة إنتاج الموسوعات الحديثية الشاملة (`hadith-encyclopedia`)

تُستخدم هذه المهارة لإجراء بحث استقصائي شامل في موضوع كبير أو معجم ألفاظ متعدد عبر جميع الكتب الـ 14 في `data/sunnah.db` وإخراج مجلد موسوعي مكتمل داخل `researches/<slug>/`.

## مسار العمل ذو المراحل الأربع

### 1. بناء المعجم اللفظي والمحاور (`queries.json` و`meta.json`)
- قسّم الموضوع إلى محاور فقهية/علمية ومعجم شامل من الجذور والمرادفات العربية (مثل: `ابل*`، `بعير*`، `ناقه*`...).
- احفظ `researches/<slug>/work/queries.json` بصيغة `{"axes": {"المحور 1": ["لفظ1*", "\"عبارة دقيقة\""], ...}}` و`researches/<slug>/work/meta.json` (`topic`, `slug`, `icon`, `description`, `axes`, `lexicon`).

### 2. الاستخراج الحتمي السريع (`0` توكن LLM)
```powershell
py scripts/sunnah_cli.py batch-extract --queries researches/<slug>/work/queries.json --out researches/<slug>/work/ --expand-clusters --shard-size 50
```
- لا تمرّر `--include-mawquf` أو `--include-maqtu` إلا بطلب صريح من الباحث.
- اقرأ `researches/<slug>/work/extraction_stats.json` لمعرفة إجمالي المتون الفريدة وتوزيع الكتب والدرجات وعدد الشرائح.

### 3. الفرز الدلالي والتحرير الموضوعي (مباشر أو متوازٍ حسب الحجم)
- **إذا كان العدد `<= 150` حديثاً:** يفرزها الوكيل الرئيسي مباشرةً ويستبعد النتائج العرضية غير المتصلة بالموضوع ويُعيّن لكل حديث `axis` و`explanation_ar` (إن طُلب بيان/شرح) في `work/verified_all.json`.
- **إذا تجاوز العدد `150` حديثاً:**
  - يطلق الوكيل الرئيسي وكلاء فرعيين بالتوازي عبر `invoke_subagent` (كل وكيل يفحص شريحة واحدة `work/shards/shard_0k.json` ويحفظ مخرجه في `work/verified/shard_0k.json`).
  - **إلزامي:** استخدام القالب [`./resources/subagent_shard_prompt.md`](./resources/subagent_shard_prompt.md) وتضمين كافة المسارات والقيود التزاماً ببروتوكول منع الهلوسة في `.agents/rules/GEMINI.md`.
  - ميزة **نقاط الحفظ (`Checkpointing`)**: إن تعثّر وكيل شريحة واحدة يُعاد تشغيل تلك الشريحة فقط دون البقية.
  - للتحقق النادر من أحاديث محورية بدرجة `unknown`: استخدم `py scripts/dorar_check.py --hadith-id <id>`.

### 4. التصدير والتدقيق الحتمي (`compile` + `audit`)
```powershell
py scripts/sunnah_cli.py compile --data researches/<slug>/work/verified_all.json --meta researches/<slug>/work/meta.json --out researches/<slug>/
py scripts/sunnah_cli.py audit --dir researches/<slug>/
```
- يولّد `compile` تلقائياً الملفات الأربعة:
  1. `فهرس_ودليل_البحث.md`
  2. `موسوعة_<slug>_الشاملة.md`
  3. `بيانات_<slug>.json`
  4. `موسوعة_وفهرس_<slug>.html`
- يجب أن ينجح `audit` برمز خروج `0` (تطابق الأعداد بين JSON/MD/HTML، اكتمال المواطن، `mukhtalaf <= 3` مضعّفين بلا ترجيح، صفر `daif_consensus`، صفر معرّفات مختلقة، وخلوّ البحث من `maqtu`/`mawquf` ما لم يُصرَّح به بـ `--allow-maqtu` / `--allow-mawquf`).

## موارد المهارة المرفقة
- قالب برومبت الموسوعة الشاملة: [`./resources/encyclopedia_prompt.md`](./resources/encyclopedia_prompt.md)
- قالب برومبت الوكيل الفرعي للشرائح: [`./resources/subagent_shard_prompt.md`](./resources/subagent_shard_prompt.md)
- قالب فهرس البحث (`Markdown`): [`./resources/report_index_template.md`](./resources/report_index_template.md)
- قالب العرض التفاعلي أوفلاين (`HTML`): [`./resources/encyclopedia_template.html`](./resources/encyclopedia_template.html)
