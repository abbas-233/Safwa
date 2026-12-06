# المواصفة 05: المهارات المتعددة، القوالب الجاهزة، والقواعد (`Phase 4b Spec — محدّثة بعد Stage B`)

> **الحالة:** **مرجع فعّال ومُحدَّث 100%** على المخطط النهائي وقرارات `Stage B` الخمسة (`cluster_id`، `unknown + dorar_check`، حصانة الصحيحين، فصل المرفوع عن الموقوف/المقطوع، و`mukhtalaf <= 3`).  
> **المعمارية:** بدون `Workspace Plugin` وبدون `run_workflow`؛ نضع المهارات مباشرة في `.agents/skills/`، والقواعد في `.agents/rules/GEMINI.md`، والقوالب الجاهزة للتعديل في `templates/`.

---

## 1. المهارات الثلاث المتخصصة في `.agents/skills/`

### أ. مهارة 1: `.agents/skills/hadith-quick-search/SKILL.md` (البحث السريع)
```markdown
---
name: hadith-quick-search
description: >-
  Use when the user asks for a quick lookup of specific hadiths, a focused fiqh issue,
  or up to ~30 hadiths from data/sunnah.db without launching subagents.
---

# مهارة البحث السريع في السنة النبوية

1. استخرج 3–8 كلمات مفتاحية عربية مطبّعة (بدون تشكيل، مع `*` للجذور عند الحاجة).
2. نفّذ: `py scripts/sunnah_cli.py search "<keywords>" --expand-clusters --limit 30 --out scratch_search.json`.
   - أضف `--include-mawquf` أو `--include-maqtu` **فقط** إذا طلب الباحث الموقوف أو المقطوع صراحةً.
3. اقرأ النتائج واعرض لكل حديث:
   - اسم الصحابي + المتن المشكول حرفياً.
   - الموطن الكامل: (الكتاب، الطبعة، جـ/ص، رقم الحديث، الباب).
   - الحكم:
     - الصحيح والحسن: يُعرض مباشرةً مع مصدره (الصحيحان محصّنان).
     - المختلف فيه (`mukhtalaf`): اذكر **من صححه/حسّنه + أهم 1 إلى 3 ممن ضعّفه بحد أقصى** بالمواطن، واترك الترجيح للباحث دون تدخل.
     - غير المحكوم (`unknown`): نبّه الباحث؛ وإن كان الحديث محورياً شغّل `py scripts/dorar_check.py --hadith-id <id>`.
   - مواضع التخريج المدمجة (`takhrij_other_sources`: العلاقة `مطابق/مختصر` + الصحابة الشواهد) والروايات الشقيقة في نفس `cluster_id` (الزيادات المستقلة أو تنبيه تعارض الرفع والوقف إن وُجد).
```

### ب. مهارة 2: `.agents/skills/hadith-encyclopedia/SKILL.md` (البحوث الشاملة والموازية)
```markdown
---
name: hadith-encyclopedia
description: >-
  Use when the user requests a comprehensive thematic or multi-term Sunnah research
  encyclopedia (hundreds of hadiths across all 14 books) with optional parallel subagents
  and full MD + JSON + HTML compilation.
---

# مهارة إنتاج الموسوعات الحديثية الشاملة

1. **بناء المعجم اللفظي (`queries.json`):** قسّم الموضوع إلى محاور فقهية ومعجم كلمات مفتاحية شاملة لـ `FTS5`.
2. **الاستخراج الحتمي (0 توكن):** شغّل `py scripts/sunnah_cli.py batch-extract --queries queries.json --expand-clusters --out researches/<slug>/work/ --shard-size 50`.
3. **الفرز الدلالي (مباشر أو متوازٍ حسب الحجم):**
   - إن كان العدد `<= 150` حديثاً: يفرزها الوكيل الرئيسي مباشرة دون وكلاء فرعيين.
   - إن تجاوز `150` حديثاً: يطلق الوكيل الرئيسي وكلاء فرعيين بالتوازي (`invoke_subagent`) مستخدماً القالب `templates/prompts/subagent_shard_prompt.md` (متوافق مع بروتوكول منع الهلوسة في `.agents/rules/GEMINI.md`)، بحيث يفحص كل وكيل شريحة واحدة ويحفظها في `work/verified/shard_0k.json`.
4. **التصدير والتدقيق الحتمي:** دمج الشرائح ← `py scripts/sunnah_cli.py compile ...` ← `py scripts/sunnah_cli.py audit ...`.
```

### ج. مهارة 3: `.agents/skills/hadith-takhrij-audit/SKILL.md` (تدقيق البحوث والمختلف فيه والعناقيد)
- تُستخدم لمراجعة أي مسودة بحث والتحقق من:
  1. عدم اختلاق رقم أو متن ومطابقة كل حديث بـ `data/sunnah.db`.
  2. إبراز الروايات الشقيقة والزيادات عبر `cluster_id` (وتنبيه تعارض الرفع والوقف عند وجود `marfu` و`mawquf` في العنقود نفسه).
  3. التزام قاعدة المختلف فيه (من صححه + بحد أقصى `3` ممن ضعّفه، وترك الحكم للباحث) والتنبيه على `unknown` أو فحصه بـ `dorar_check.py`.
  4. عدم تسرب `maqtu` أو `mawquf` بدون طلب صريح، وخلو البحث من `daif_consensus`.

---

## 2. مكتبة القوالب والسكربتات القابلة للتعديل السريع (`templates/`)

| الملف | الوظيفة وطريقة الاستخدام |
|---|---|
| `templates/prompts/quick_research_prompt.md` | برومبت جاهز تنسخه وتضع فيه موضوعك للبحث السريع. |
| `templates/prompts/encyclopedia_prompt.md` | برومبت جاهز لبدء بحث موسوعي ضخم مع خيارات تضمين الموقوف/المقطوع وتوسيع العناقيد. |
| `templates/prompts/subagent_shard_prompt.md` | قالب برومبت كامل ومغلق (يحقق بروتوكول منع الهلوسة في `GEMINI.md`) يُعطى لكل وكيل فرعي يفحص شريحة أحاديث. |
| `templates/report_index_template.md` | قالب `فهرس_ودليل_البحث.md` بجداول الإحصاء والمعجم اللفظي. |
| `templates/encyclopedia_template.html` | قالب الـ `HTML` التفاعلي العربي المطوّر عن `بحث الإبل` مع دعم `cluster_id` و`takhrij_other_sources` (`relation` والشواهد). |
| `templates/custom_query_template.py` | سكربت بايثون قصير وجاهز للتعديل بسطرين لأي استعلام مخصص أو مقارنة إحصائية على `data/sunnah.db`. |

### نموذج محدّث لـ `templates/custom_query_template.py` (متطابق 100% مع الـ `DDL` الموحّد)
```python
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

DB_PATH = Path("data/sunnah.db")
KEYWORDS = "ابل* OR بعير* OR جمل* OR ناقه*"  # عدّل هذا السطر فقط لأي بحث مخصص
INCLUDE_MAWQUF = False                        # غيّرها إلى True لضم الموقوفات
INCLUDE_MAQTU = False                         # غيّرها إلى True لضم الآثار المقطوعة

conn = sqlite3.connect(f"file:{DB_PATH.resolve().as_posix()}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
sql = """
WITH fts AS (
    SELECT rowid AS hadith_id, bm25(hadiths_fts, 10.0, 2.0, 1.0) AS score
    FROM hadiths_fts WHERE hadiths_fts MATCH ?
)
SELECT h.id, b.name_ar, b.edition_ar, b.tier, h.vol, h.page_num, h.hadith_num,
       h.chapter_ar, h.sahabi_name, h.matn_original, h.narration_type,
       h.grade_tier, h.grade_authenticated_by, h.grade_weakened_by, h.grade_note_ar,
       h.takhrij_other_sources, h.cluster_id
FROM fts
JOIN hadiths h ON h.id = fts.hadith_id
JOIN books b ON b.book_id = h.book_id
WHERE h.narration_type IN ('marfu','qudsi','muallaq')
   OR (? = 1 AND h.narration_type = 'mawquf')
   OR (? = 1 AND h.narration_type = 'maqtu')
ORDER BY b.tier ASC, fts.score ASC LIMIT 50
"""
rows = [dict(r) for r in conn.execute(sql, (KEYWORDS, int(INCLUDE_MAWQUF), int(INCLUDE_MAQTU))).fetchall()]
conn.close()
print(f"Found {len(rows)} unique hadiths")
Path("custom_results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
```

---

## 3. تحديث `.agents/rules/GEMINI.md` (قاعدة مختصرة بجانب بروتوكول الوكلاء الفرعيين)
تُضاف فقرة موجزة (`< 2 KB`) إلى [`.agents/rules/GEMINI.md`](../../.agents/rules/GEMINI.md) تُلزم الوكيل بالقواعد العلمية الخمس:
1. المصدر الحصري للأحاديث هو `data/sunnah.db` عبر `py scripts/sunnah_cli.py` (يُمنع الاعتماد على `hadith-json/` أو ذاكرة النموذج).
2. ذكر الموطن الكامل لكل حديث: `(الصحابي، المتن المشكول حرفياً، الكتاب والطبعة، الجزء والصفحة ورقم الحديث، مواضع التخريج المدمجة، والروايات الشقيقة عبر cluster_id)`.
3. في المختلف فيه (`mukhtalaf`): ذكر **من صححه/حسّنه + أهم 1 إلى 3 ممن ضعّفه بحد أقصى** بالمواطن، وترك الترجيح للباحث مطلقاً (مع احترام حصانة الصحيحين).
4. في غير المحكوم (`unknown`): يُوسم بوضوح، ويمكن التحقق النادر عبر `py scripts/dorar_check.py --hadith-id <id>` عند الطلب.
5. فصل الآثار المقطوعة (`maqtu`) والموقوفة (`mawquf`) عن الأحاديث النبوية إلا عند طلب الباحث لها صراحةً، مع إبراز تعارض الرفع والوقف عند ظهوره في `cluster_id`.
