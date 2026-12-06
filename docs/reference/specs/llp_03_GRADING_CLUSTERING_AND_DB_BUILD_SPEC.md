# المواصفة 03: التنقية المسبقة، حذف المكررات وحفظ الزيادات، وبناء `sunnah.db` (`Phase 3 Spec`)

> [!WARNING]
> **مواصفة أرشيفية مستبدَلة (`SUPERSEDED`):** استُبدل الملف الموحّد `deduplicate_and_build_db.py` وقصاصات `ziyadat_json` بخط أنابيب **`Stage B` المفكّك (`B0 → B4`: `resolve_kinship_sahabi.py` ← `global_grading.py` ← `global_dedupe.py` ← `global_merge_and_build.py`)** وبنظام العناقيد `cluster_id` وجدول الحجر الصحي `dropped_hadiths`، وقد اكتملت واعتُمدت بالكامل (`✅ CERTIFIED`).
> **المرجعية الحديثة والمعتمدة:** [`O&A/07_stage_b_breakdown_plan.md`](../O&A/07_stage_b_breakdown_plan.md) و[`O&A/08_stage_b_roadmap.md`](../O&A/08_stage_b_roadmap.md) و[`02_DATABASE_SCHEMA_AND_PIPELINE.md`](../02_DATABASE_SCHEMA_AND_PIPELINE.md) و[`book_reports/15_GLOBAL_DB_BUILD_REPORT.md`](../book_reports/15_GLOBAL_DB_BUILD_REPORT.md).

> **المخرج البرمجي:** `scripts/pipeline/deduplicate_and_build_db.py`  
> **الناتج النهائي:** قاعدة بيانات `data/sunnah.db` صافية ومنقّاة من المنبع (**بلا أسانيد، بلا مكررات عبر الـ 14 كتاباً، وبلا ضعيف متفق عليه**).

---

## 1. قواعد التصنيف والحذف المسبق للأحكام (`Pre-Ingestion Grade Filter`)

قبل إدخال أي سجل إلى قاعدة البيانات:

1. **إسقاط مباشر (`DROP` — لا يدخل `sunnah.db` إطلاقاً):**
   - أي حديث حكم عليه المحقق بـ: `موضوع | باطل | كذب | لا أصل له | ضعيف جداً | واهٍ | منكر جداً | متروك | ساقط | تالف` دون وجود مصحّح أو محسّن معتبر له.
   - أي حديث متفق على ضعفه (`إسناده ضعيف` / `حديث ضعيف` / `منقطع` / `مرسل`) **ولم يصححه ولم يحسنه أحد** (يُحذف نهائياً من القاعدة، بينما تبقى الآثار المقطوعة `maqtu` بدون أسانيدها في القاعدة مع عزلها للطلب الصريح).
   - أي حديث في مجمع الزوائد (`61`) وُسم بـ `is_ahmad_only_in_majma = True` (لأنه مكرر صرف لمسند أحمد الموجود كاملاً).

2. **إبقاء وتنسيق المختلف فيه (`mukhtalaf`) بضابط الاختصار (`MAX_WEAKENERS = 3`):**
   - أي حديث **صححه أو حسّنه عالم واحد على الأقل** (مثل تصحيح/تحسين الترمذي أو الحاكم أو الهيثمي أو ابن حجر أو ابن خزيمة أو الألباني أو الأرنؤوط) وتكلم فيه غيره بضعف ← **يبقى في القاعدة بوسم `grade_tier = 'mukhtalaf'`**.
   - **قاعدة الاختصار الصارمة لمنع تعقيد البحث:**
     - `grade_authenticated_by`: يذكر باختصار **من صححه أو حسّنه** مع الموطن.
     - `grade_weakened_by`: يقتصر على **أهم 1 إلى 3 ممن ضعّفه بحد أقصى (`[:3]`)** وفق ترتيب الأولوية (الذهبي، الأرنؤوط، الألباني، ابن حجر، أبو حاتم/الدارقطني/البخاري/أحمد) مع الموطن (الكتاب والجزء والصفحة)، **دون سرد عشرات الأقوال ودون ترجيح من الوكيل**.

```python
from __future__ import annotations

import re

CONSENSUS_WEAK_RE = re.compile(
    r"(?:موضوع|باطل|كذب|لا اصل له|ضعيف جدا|واه|واهي|منكر جدا|متروك|ساقط|تالف|شبه موضوع)"
)
AUTH_RE = re.compile(
    r"(?:اسناده صحيح|حديث صحيح|صحيح لغيره|رجاله رجال الصحيح|رجاله ثقات|علي شرط الشيخين|علي شرط البخاري|علي شرط مسلم|صحيح الاسناد|اسناده حسن|حديث حسن|حسن لغيره|حسن صحيح|اسناده قوي|اسناده جيد)"
)
WEAK_RE = re.compile(
    r"(?:اسناده ضعيف|حديث ضعيف|ضعيف الاسناد|فيه ضعف|منقطع|مرسل|معضل|فيه لين|فيه فلان وهو ضعيف|ضعفه)"
)


def format_mukhtalaf_weakeners(weakeners: list[str], max_items: int = 3) -> str:
    """Keep at most the top 3 scholars who weakened the hadith to avoid bloating research."""
    deduped = list(dict.fromkeys(w.strip() for w in weakeners if w.strip()))
    return "؛ ".join(deduped[:max_items])
```

---

## 2. حذف المكررات عبر الكتب الـ 14 كلها (بما فيها مسند أحمد مع الكتب الستة) وحفظ الزيادات

### أ. خوارزمية المطابقة السريعة ($O(N)$ بدون مكتبات معقدة)
1. **المرحلة 1 (التطابق الحرفي):** تجميع فوري لكل السجلات ذات نفس `matn_hash`.
2. **المرحلة 2 (فهرس 3-Gram Shingles):** تقسيم الكلمات الدلالية في `matn_clean` (بعد حذف كلمات الوقف مثل `في، من، قال، رسول، الله، صلى، عليه، وسلم`) إلى ثلاثيات كلمات متجاورة (`3-grams`) مع إسقاط الثلاثيات شديدة التكرار (`df > 400`).
3. **المرحلة 3 (قياس التشابه + Union-Find):**
   - حساب نسبة تشابه مجموعة الكلمات الدلالية بين كل زوج مرشح (باستخدام `rapidfuzz.fuzz.token_set_ratio` إن كانت مثبتة، أو مقياس Jaccard + `difflib.SequenceMatcher` المدمج في Python 3.13 تلقائياً!).
   - دمج الأزواج المتطابقة (`similarity >= 0.82` و`shared_rare_tokens >= 4`) في مجموعة واحدة.

### ب. اختيار الصف الواحد الممثّل (`representative_score`)
لكل مجموعة متون متكررة (عبر البخاري، مسلم، السنن الأربعة، مسند أحمد، الدارمي، الزوائد، المستدرك، ابن خزيمة)، **نُبقي صفاً واحداً فقط في `data/sunnah.db`**:

```python
from __future__ import annotations

GRADE_SCORE: dict[str, int] = {
    "sahih": 400,
    "hasan": 250,
    "mukhtalaf": 150,
    "unknown": 50,
}

TYPE_SCORE: dict[str, int] = {
    "marfu": 150,
    "qudsi": 150,
    "muallaq": 20,
    "mawquf": -50,
    "maqtu": -200,
}


def representative_score(
    authority_weight: int,
    grade_tier: str,
    narration_type: str,
    matn_word_count: int,
) -> int:
    """Choose the soundest + fullest Matn as the single row kept in sunnah.db."""
    return (
        authority_weight * 10
        + GRADE_SCORE.get(grade_tier, 0)
        + TYPE_SCORE.get(narration_type, 0)
        + min(matn_word_count, 180) * 2
    )
```

> **مثالان حقيقيان على دقة المعادلة واستخراج الزيادات:**
> 1. **حديث التسبيح دبر الصلاة:** في البخاري (`843`) لفظ مختصر دون تمام المائة، وفي مسلم (`597`) زيادة *«وقال تمام المائة: لا إله إلا الله وحده لا شريك له... غفرت خطاياه وإن كانت مثل زبد البحر»* ← تفوز الرواية الأتم لفظاً ويُدمج موضع الصحيح الآخر في `takhrij_other_sources` (أو تُحفظ الزيادة كاملةً في `ziyadat_json`).
> 2. **الوضوء من لحوم الإبل:** في مسلم (`360`) الوضوء من لحوم الإبل، وفي أبي داود (`184`) ومسند أحمد (`18595`) زيادة حكم ثانٍ: *«لا تصلوا في مبارك الإبل فإنها من الشياطين، وصلوا في مرابض الغنم فإنها بركة»* ← يُحفظ المتن دون تكراره 15 مرة، وتُرفق الزيادة الفقهية في `ziyadat_json` ببيانات `(الكتاب، الجزء، الصفحة، الرقم، الحكم)`!

### ج. دمج التخريج والزيادات وحذف الصفوف المكررة
- كل عضو آخر في المجموعة **لا يُضاف كصف جديد في جدول `hadiths`**:
  1. تُضاف بطاقته المختصرة إلى قائمة `takhrij_other_sources` داخل الصف الممثّل:
     `{"book": "مسند أحمد", "vol": "30", "page": 452, "num": "18595", "grade": "إسناده صحيح (الأرنؤوط)"}`.
  2. إذا احتوى على **زيادة لفظية جديدة** (`>= 5` كلمات دلالية متصلة غير موجودة في الممثّل عبر `difflib.SequenceMatcher`) ← يُستخرج المقطع المشكول الزائد ويُحفظ في `ziyadat_json` داخل نفس الصف الممثّل.
  3. **توريث الحكم:** إذا كان الصف الممثّل أو أحد أعضائه `unknown` (كأفراد من سنن النسائي `829`)، يرث حكم الرواية المحكومة في نفس المجموعة مع تدوين المصدر.

---

## 3. بناء `data/sunnah.db` السريع (`WAL + FTS5`)
1. البناء في ملف مؤقت `data/sunnah.db.building` مع `PRAGMA journal_mode = MEMORY; PRAGMA synchronous = OFF;`.
2. تنفيذ مخطط الـ DDL الصافي من [`02_DATABASE_SCHEMA_AND_PIPELINE.md`](../02_DATABASE_SCHEMA_AND_PIPELINE.md) وإدخال `books` (14 صفاً) ثم `hadiths` (الصفوف الفريدة الصافية فقط!).
3. تشغيل:
   ```sql
   INSERT INTO hadiths_fts(hadiths_fts) VALUES('rebuild');
   INSERT INTO hadiths_fts(hadiths_fts) VALUES('optimize');
   ANALYZE;
   PRAGMA integrity_check;
   PRAGMA journal_mode = WAL;
   PRAGMA synchronous = NORMAL;
   PRAGMA wal_checkpoint(TRUNCATE);
   ```
4. الاستبدال الذرّي: `os.replace("data/sunnah.db.building", "data/sunnah.db")`.
