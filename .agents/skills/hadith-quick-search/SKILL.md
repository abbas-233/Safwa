---
name: hadith-quick-search
description: >-
  Use when the user asks for a quick lookup of specific hadiths, a focused fiqh or thematic
  question, or up to ~30 hadiths from data/sunnah.db without launching parallel subagents.
---

# مهارة البحث السريع في السنة النبوية (`hadith-quick-search`)

تُستخدم هذه المهارة عند البحث السريع أو التحقق الموضعي من حديث أو مسألة محددة عبر قاعدة البيانات المحلية الصافية `data/sunnah.db` (الكتب الـ 14 المعتمدة).

## خطوات التنفيذ المنضبطة
1. **توليد كلمات البحث المطبّعة:** استخرج `3–8` كلمات أو جذور عربية واضحة (بدون تشكيل، مع `OR` و`*` للجذور أو `"..."` للعبارات الدقيقة).
2. **الاستعلام الفوري عبر `sunnah_cli.py` (بوضع `mode=ro`):**
   ```powershell
   py scripts/sunnah_cli.py search "<keywords>" --expand-clusters --limit 30 --out scratch_search.json
   ```
   - أضف `--include-mawquf` **فقط** إذا طلب الباحث الموقوفات صراحةً.
   - أضف `--include-maqtu` **فقط** إذا طلب الباحث الآثار المقطوعة صراحةً.
   - يمكن تصفية الطبقات بـ `--tiers 1` أو `--tiers 1,2` أو الدرجات بـ `--grades sahih,hasan`.
   - لاستعراض عنقود بعينه (`زيادات لفظية` أو `تعارض رفع ووقف`):
     ```powershell
     py scripts/sunnah_cli.py cluster <cluster_id>
     ```
3. **قراءة النتائج وصياغة الجواب التوثيقي:**
   اعرض لكل حديث بدقة ومن غير اختلاق:
   - **الصحابي / القائل** + **المتن المشكول حرفياً** (`matn_original`).
   - **الموطن الكامل:** `(الكتاب، الطبعة، جـ/ص، رقم الحديث، الباب)`.
   - **الحكم الحديثي:**
     - `sahih` / `hasan`: يُذكر الحكم ومصدره مباشرةً (مسانيد البخاري ومسلم محصّنة قطعاً).
     - `mukhtalaf`: يُذكر باختصار **من صحّحه أو حسّنه + أهم `1` إلى `3` ممن ضعّفه بحد أقصى** بالمواطن، **ويُمنع الوكيل من الترجيح — الحكم النهائي للباحث**.
     - `unknown`: يُوسم بوضوح أنّه غير محكوم في المصادر الـ 14؛ وإذا كان الحديث محورياً وطلب الباحث التحقق شغّل:
       ```powershell
       py scripts/dorar_check.py --hadith-id <hadith_id>
       ```
   - **مواضع التخريج المدمجة (`takhrij_other_sources`):** مع ذكر العلاقة (`مطابق` / `مختصر` / `تفرد أحمد في المجمع` / `معلق`) وأسماء الصحابة الشواهد إن وُجدت.
   - **الروايات الشقيقة في العنقود (`cluster_peers`):** إبراز الزيادات اللفظية المستقلة، والتنبيه الصريح على **تعارض الرفع والوقف** عند اجتماع `marfu`/`qudsi` مع `mawquf`/`maqtu` في نفس `cluster_id`.
4. **تنظيف الملفات المؤقتة:** احذف أي ملف مؤقت مثل `scratch_search.json` بعد إنهاء الإجابة إذا لم يطلب الباحث حفظه.

## موارد المهارة المرفقة
- قالب برومبت البحث السريع للباحث: [`./resources/quick_research_prompt.md`](./resources/quick_research_prompt.md)
- قالب سكربت الاستعلام المخصص (`Python`): [`./scripts/custom_query_template.py`](./scripts/custom_query_template.py)
