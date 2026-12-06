---
name: hadith-takhrij-audit
description: >-
  Use when auditing or reviewing an existing Sunnah research folder or draft to verify
  citations against data/sunnah.db, check mukhtalaf <= 3 weakeners neutrality, inspect
  cluster_id verbal additions and marfu/mawquf conflicts, and prevent maqtu leaks.
---

# مهارة تدقيق التخريج والمختلف فيه والعناقيد (`hadith-takhrij-audit`)

تُستخدم هذه المهارة لمراجعة أي مجلد بحث في `researches/<slug>/` أو أي مسودة حديثية والتحقق الصارم من سلامتها العلمية والبرمجية مقابل `data/sunnah.db`.

## قائمة التدقيق الإلزامية

1. **التدقيق الآلي الأول عبر `sunnah_cli.py audit`:**
   ```powershell
   py scripts/sunnah_cli.py audit --dir researches/<slug>/
   ```
   *(أضف `--allow-maqtu` أو `--allow-mawquf` فقط إذا كان الباحث قد طلبهما صراحةً في نطاق البحث).*
   - يتحقق تلقائياً من: تطابق الأعداد بين `JSON` و`Markdown` و`HTML`، وجود كافة المعرّفات `hadith_id` فعلياً في `data/sunnah.db` (`0` اختلاق)، خلوّ القالب من أي رموز غير مستبدلة، وخلوّ البيانات من `daif_consensus`.

2. **مراجعة قاعدة المختلف فيه (`mukhtalaf`):**
   - التأكد من ذكر **من صحّحه أو حسّنه** + **أهم `1` إلى `3` ممن ضعّفه بحد أقصى** (مفصولين بـ `؛`) مع الموطن.
   - التأكد من **عدم تدخل الوكيل في الترجيح** وترك الحكم النهائي للباحث.
   - التأكد من التزام **حصانة الصحيحين** (لا يُوسم أي حديث مرفوع/قدسي مسند في البخاري أو مسلم بأنه `mukhtalaf`).

3. **فحص العناقيد والزيادات وتعارض الرفع والوقف (`cluster_id`):**
   - للأحاديث المحورية ذات `cluster_id`، شغّل `py scripts/sunnah_cli.py cluster <cluster_id>` للتأكد من:
     - عدم إغفال أي زيادة لفظية مؤثرة في رواية شقيقة.
     - إبراز تنبيه **تعارض الرفع والوقف** متى اجتمع `marfu`/`qudsi` مع `mawquf`/`maqtu` في العنقود ذاته.

4. **فحص حالات `unknown` النادرة:**
   - لأي حديث محوري بقي بدرجة `unknown`، تحقق هل وُسم بوضوح للمراجعة، واستخدم `py scripts/dorar_check.py --hadith-id <id>` إذا طلب الباحث استكمال حكمه من الدرر السنية (مع الكاش التلقائي في `dorar_cache`).

5. **مراجعة عزل الموقوف والمقطوع (`mawquf` / `maqtu`):**
   - التأكد من عدم تسلّل أي أثر مقطوع (`maqtu`) أو موقوف (`mawquf`) في بحث أحاديث مرفوعة دون طلب صريح.

## موارد المهارة المرفقة
- قالب برومبت التدقيق السريع للباحث: [`./resources/audit_prompt.md`](./resources/audit_prompt.md)
