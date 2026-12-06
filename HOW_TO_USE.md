# الدليل الشامل لاستخدام صَفوة (`Safwa`) — محرك البحث العلمي في السنة النبوية (`HOW_TO_USE.md`)

> **الحالة:** **✅ جاهز للإنتاج والبحث العلمي (`PRODUCTION READY` — `57 / 57` اختباراً آلياً ناجحاً بلا تحذيرات)**  
> **قاعدة البيانات المحلية الصافية:** [`data/sunnah.db`](./data/sunnah.db) (`183.42 MB` | `SQLite 3.50.4` | وضع `WAL` + فهرس `FTS5`)  
> **بيئة التشغيل:** `Python 3.13.7` عبر الأمر `py` مباشرة (بلا `.venv`، بلا `MCP`، بلا `Plugin`، وبلا أي مكتبات خارجية مطلوبة للاستعلام أو التصدير)  
> **إجمالي المحتوى المحقَّق:** **`14`** كتاباً معتمداً | **`65,143`** متناً صافياً فريداً | **`90,930`** موضع تخريج محفوظاً | **`8,885`** عنقوداً عالمياً | **`15,881`** سجلاً في الحجر الصحي المعزول تماماً عن البحث.

---

## فهرس الدليل (`Table of Contents`)

1. [البدء السريع في دقيقتين (`Quick Start`)](#1-البدء-السريع-في-دقيقتين-quick-start)
2. [محتوى قاعدة البيانات والمنهج العلمي المعتمد (`Corpus & Scholarly Policy`)](#2-محتوى-قاعدة-البيانات-والمنهج-العلمي-المعتمد-corpus--scholarly-policy)
3. [الاستخدام عبر وكيل الذكاء الاصطناعي (`Using with Antigravity AI`)](#3-الاستخدام-عبر-وكيل-الذكاء-الاصطناعي-using-with-antigravity-ai)
4. [الدليل الكامل لسطر الأوامر (`CLI Reference — scripts/sunnah_cli.py`)](#4-الدليل-الكامل-لسطر-الأوامر-cli-reference--scriptssunnah_clipy)
5. [التحقق عند الطلب من الدرر السنية (`On-Demand Grading — scripts/dorar_check.py`)](#5-التحقق-عند-الطلب-من-الدرر-السنية-on-demand-grading--scriptsdorar_checkpy)
6. [المخرجات والنسخة التفاعلية والقوالب (`Outputs, HTML Viewer & Templates`)](#6-المخرجات-والنسخة-التفاعلية-والقوالب-outputs-html-viewer--templates)
7. [الاستخدام المباشر لقاعدة البيانات عبر SQL وPython (`Direct DB & Python Usage`)](#7-الاستخدام-المباشر-لقاعدة-البيانات-عبر-sql-وpython-direct-db--python-usage)
8. [خريطة ملفات ومجلدات المشروع (`Project Structure Map`)](#8-خريطة-ملفات-ومجلدات-المشروع-project-structure-map)
9. [الاختبارات والصيانة وإعادة البناء (`Testing, Maintenance & Rebuilding`)](#9-الاختبارات-والصيانة-وإعادة-البناء-testing-maintenance--rebuilding)
10. [استكشاف الأخطاء وحلّها (`Troubleshooting & FAQ`)](#10-استكشاف-الأخطاء-وحلّها-troubleshooting--faq)

---

## 1. البدء السريع في دقيقتين (`Quick Start`)

### المتطلبات
- **نظام التشغيل:** Windows (PowerShell / Terminal)، كما يعمل السكربت على أي نظام يوفّر Python 3.11+ مع دعم `FTS5` في `sqlite3`.
- **Python:** المثبَّت في البيئة عبر الأمر `py` (`Python 3.13.7` + `SQLite 3.50.4`).
- **لا حاجة للإنترنت** في البحث أو التصدير أو التدقيق أو تصفح الموسوعات التفاعلية (`HTML`). يُستخدم الإنترنت **فقط** في حالتين اختياريتين:
  1. التحقق النادر عند الطلب من حديث `unknown` عبر `scripts/dorar_check.py`.
  2. إعادة تحميل الكتب الخام من `turath.io` (وقد اكتملت وحُفظت محلياً).

### اختبر النظام الآن بأربعة أوامر مباشرة (من جذر المشروع)

```powershell
# 1. عرض بطاقة الإحصاء الكاملة لقاعدة البيانات والكتب الـ 14
py scripts/sunnah_cli.py stats

# 2. بحث فوري في المتون الصافية مع توسيع العناقيد (الطبقة 1 فقط، أول 5 نتائج)
py scripts/sunnah_cli.py search "السواك" --tiers 1 --limit 5 --expand-clusters

# 3. استعراض عنقود زيادات لفظية أو تعارض رفع ووقف حقيقي
py scripts/sunnah_cli.py cluster gc_04374
py scripts/sunnah_cli.py cluster gc_05777

# 4. التحقق من سلامة كامل المشروع وقاعدة البيانات والأدوات (57 اختباراً)
py -m unittest -v tests.test_cli_and_templates tests.test_db_gates tests.test_unit_rules
```

> **ملاحظة ترميز العربية في PowerShell:** سكربتات `sunnah_cli.py` و`dorar_check.py` تضبط مخرجاتها على `UTF-8` تلقائياً. إن ظهرت الحروف العربية مرمَّزة بشكل غير سليم في نافذة الطرفية القديمة، نفّذ مرة واحدة في الجلسة:
> ```powershell
> chcp 65001 | Out-Null; [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
> ```

---

## 2. محتوى قاعدة البيانات والمنهج العلمي المعتمد (`Corpus & Scholarly Policy`)

تعتمد قاعدة البيانات [`data/sunnah.db`](./data/sunnah.db) على **تنقية مسبقة قبل الإدخال (`Pre-Cleaned Ingestion`)**؛ أي إنها صافية مسبقاً من:
- سلاسل الأسانيد (مع الاحتفاظ بـ **اسم الصحابي / القائل** فقط).
- التكرار الحرفي المتطابق عبر الكتب الـ 14 (مع **طيّ جميع المواضع المتطابقة والمختصرة داخل `takhrij_other_sources` دون ضياع موضع واحد**).
- الأحاديث المتفق على ضعفها أو وضعها (مع **عزلها في جدول حجر صحي غير مفهرس `dropped_hadiths`** للتدقيق الجنائي فقط).
- الشروح والحواشي ووسوم HTML والرموز غير المقروءة.

### 2.1 جدول الكتب الـ 14 المعتمدة (أرقام فعلية من `data/sunnah.db`)

| الطبقة | `book_id` | الوزن | الكتاب (`name_ar`) | الطبعة المعتمدة (`edition_ar`) | صفوف ممثَّلة (`hadith_count`) | إجمالي المواضع (`citation_count`) | محجور (`dropped`) | محجور مربوط بمتن صحيح |
| :-: | ---: | :-: | --- | --- | ---: | ---: | ---: | ---: |
| `T1` | `1681` | `100` | **صحيح البخاري** (`bukhari`) | دار طوق النجاة (السلطانية — تصوير د. محمد زهير الناصر، ترقيم عبد الباقي) | **6,376** | 7,868 | 0 | 0 |
| `T1` | `1727` | `98` | **صحيح مسلم** (`muslim`) | دار إحياء التراث العربي / عيسى البابي الحلبي (تحقيق محمد فؤاد عبد الباقي) | **5,716** | 7,458 | 0 | 0 |
| `T1` | `1699` | `88` | **موطأ الإمام مالك** (`malik`) | دار إحياء التراث العربي (رواية يحيى الليثي — تحقيق عبد الباقي، 1985م) | **1,597** | 2,014 | 0 | 0 |
| `T1` | `829` | `86` | **سنن النسائي (المجتبى)** (`nasai`) | الطبعة المصرية بترقيم عبد الفتاح أبو غدة *(جرّدت من شرح السيوطي وحاشية السندي)* | **3,872** | 5,766 | 0 | 0 |
| `T1` | `117359` | `85` | **سنن أبي داود** (`abudawud`) | دار الرسالة العالمية (تحقيق شعيب الأرنؤوط ومحمد كامل قره بللي، 2009م) | **3,442** | 4,613 | 691 | 53 |
| `T1` | `1363` | `84` | **جامع الترمذي** (`tirmidhi`) | دار الرسالة العالمية (تحقيق شعيب الأرنؤوط وفريقه، 2009م) | **2,397** | 3,822 | 481 | 32 |
| `T1` | `25794` | `82` | **مسند الإمام أحمد** (`ahmad`) | مؤسسة الرسالة (تحقيق شعيب الأرنؤوط وعادل مرشد وآخرين — 50 مجلداً، 2001م) | **16,433** | 24,853 | 2,840 | 591 |
| `T1` | `98138` | `80` | **سنن ابن ماجه** (`ibnmajah`) | دار الرسالة العالمية (تحقيق شعيب الأرنؤوط وآخرين، 2009م) | **2,065** | 3,593 | 823 | 62 |
| `T1` | `21795` | `78` | **سنن الدارمي** (`darimi`) | دار المغني (تحقيق حسين سليم أسد الداراني، 2000م) | **1,977** | 2,857 | 684 | 67 |
| `T2` | `14440` | `76` | **صحيح موارد الظمآن إلى زوائد ابن حبان** (`sahih_mawarid`) | دار الصميعي (الشيخ محمد ناصر الدين الألباني، 2002م — جزءان) | **1,496** | 2,237 | 0 | 0 |
| `T2` | `61` | `70` | **مجمع الزوائد ومنبع الفوائد** (`majma_zawaid`) | مكتبة القدسي (تحقيق حسام الدين القدسي، 1994م — 10 أجزاء) | **7,446** | 9,723 | 9,039 | 1,082 |
| `T2` | `22804` | `68` | **المطالب العالية بزوائد المسانيد الثمانية** (`matalib_aliyah`) | دار العاصمة ودار الغيث (17 رسالة جامعية بتنسيق د. سعد الشثري، 19 مجلداً) | **4,166** | 5,041 | 276 | 19 |
| `T3` | `1446` | `75` | **صحيح ابن خزيمة** (`ibn_khuzaymah`) | المكتب الإسلامي (تحقيق محمد مصطفى الأعظمي مع تعليقات الألباني، 4 مجلدات) | **2,031** | 3,009 | 74 | 11 |
| `T3` | `1200` | `65` | **المستدرك على الصحيحين (وبذيله تلخيص الذهبي)** (`mustadrak`) | دار المنهاج القويم (الفريق العلمي لمكتب خدمة السنة، 2018م — 11 مجلداً) | **6,129** | 8,076 | 973 | 73 |
| — | — | — | **الإجمالي (`14` كتاباً)** | — | **65,143** | **90,930** | **15,881** | **1,990** |

**معنى الطبقات الثلاث (`tier`):**
- **`T1` (الأصول التسعة):** الأولوية القصوى في التمثيل والترتيب عند تطابق المتون.
- **`T2` (الزوائد الصافية الثلاثة):** تستوعب زوائد المعجمات الثلاثة للطبراني، وأبي يعلى، والبزار، وابن حبان، والمسانيد الثمانية دون تضخيم التكرار.
- **`T3` (الكتابان المكملان):** تُطوى متطابقاتهما تلقائياً داخل الأصول التسعة، وتبقى زوائدهما الصافية مفهرسة مع تصفية تساهل الحاكم بمتابعة تلخيص الذهبي.

### 2.2 توزيع الدرجات الحديثية (`grade_tier`) وأنواع النصوص (`narration_type`)

| الدرجة (`grade_tier`) | العدد في `hadiths` | النسبة | المعنى والسياسة المتّبعة |
| --- | ---: | ---: | --- |
| `sahih` (صحيح) | **46,739** | `71.7%` | صحيح أو لغيره أو مسند مرفوع/قدسي في الصحيحين (محصّن). |
| `hasan` (حسن) | **5,236** | `8.0%` | حسن لذاته أو لغيره أو جيد الإسناد. |
| `mukhtalaf` (مختلف فيه) | **3,622** | `5.6%` | يُعرض **المصحّح/المحسّن + أهم `1` إلى `3` ممن ضعّفه بحد أقصى**، **ويُترك الترجيح للباحث**. |
| `unknown` (غير محكوم) | **9,546** | `14.7%` | لم يظهر له حكم صريح في طبعته ولا بديل مطابق محكوم؛ يُوسم بوضوح ويُتحقق عند الطلب عبر `dorar_check.py`. |
| *(معزول)* `dropped_hadiths` | *(15,881)* | *خارج FTS5* | الضعيف المتفق عليه والموضوع — **معزول 100% عن البحث** (`1,990` منها مربوط ببديل صحيح لمتنه عبر `rescued_into_hadith_id`). |

| نوع النص (`narration_type`) | العدد | السلوك الافتراضي في `search` و`batch-extract` |
| --- | ---: | --- |
| `marfu` (مرفوع للنبي ﷺ) | **55,705** | ✅ يظهر افتراضياً |
| `qudsi` (حديث قدسي) | **270** | ✅ يظهر افتراضياً |
| `muallaq` (معلّق — خصوصاً البخاري) | **616** | ✅ يظهر افتراضياً |
| `mawquf` (موقوف على صحابي) | **5,970** | ⛔ مخفي افتراضياً — يظهر فقط مع `--include-mawquf` |
| `maqtu` (مقطوع على تابعي أو إمام) | **2,582** | ⛔ مخفي افتراضياً — يظهر فقط مع `--include-maqtu` |

### 2.3 القواعد العلمية الستّ المحكَّمة داخل القاعدة والأدوات

1. **المصدر الموثوق الوحيد:** كل بحث وتخريج ينطلق من `data/sunnah.db` عبر `scripts/sunnah_cli.py` أو استعلامات القراءة فقط — ولا يُرجع أبداً للملفات الخام أو أي أرشيفات قديمة أو ذاكرة النموذج.
2. **حفظ جميع المواضع المطوية (`takhrij_other_sources`):** عند طيّ المتطابقات والمختصرات (`25,787` موضعاً مطوياً)، تُحفظ كل إحالة بكتابها وجزئها وصفحتها ورقمها وحكمها وعلاقتها الدقيقة:
   - `مطابق` (`14,055`) | `موضع آخر في نفس الكتاب` (`6,212`) | `مختصر` (`3,637`) | `متابعة/إحالة في نفس الكتاب` (`1,158`) | `تفرد أحمد في المجمع` (`674`) | `معلق` (`51`) — منها `2,513` موضعاً يحمل اسم **الصحابي الشاهد** (`sahabi_name`).
3. **العناقيد العالمية (`cluster_id`) للزيادات وتعارض الرفع والوقف:**
   - بدلاً من دمج روايات فيها زيادات لفظية مؤثرة، تُربط بعنقود عالمي مشترك (`8,885` عنقوداً تضم `30,251` صفاً، بأقصى حجم `<= 25`).
   - **قاعدة فصل المرفوع عن الموقوف:** لا يُدمج مرفوع/قدسي بموقوف/مقطوع مطلقاً (`0` مخالفة)، بل يُربطان في نفس العنقود مع تنبيه صريح بـ **`تعارض رفع ووقف`** (`764` عنقوداً، مثل البخاري `#939` مرفوعاً مقابل ابن ماجه `#1099` موقوفاً في `gc_05777`).
4. **حياد المختلف فيه (`mukhtalaf`) وحصانة الصحيحين:**
   - مسانيد البخاري (`1681`) ومسلم (`1727`) المرفوعة والقدسية تبقى `sahih` قطعاً (`0` مخالفة).
   - في المختلف فيه يُذكر المصحّح/المحسّن + **أهم `1–3` ممن ضعّفه بحد أقصى**، ولا يُرجّح النظام أو الوكيل بين الأقوال.
   - تضعيفُ إسنادٍ مفرد في كتابٍ ما لا يُسقط متناً صحيحاً من طريق آخر (قاعدة التفريق بين تضعيف الإسناد وتضعيف المتن).
5. **شفافية غير المحكوم (`unknown`) والتحقق عند الطلب:** تبقى الصفوف بلا حكم صريح موسومة بـ `unknown` ولا تُخترع لها درجات، مع إمكانية فحص المهم منها بـ `scripts/dorar_check.py`.
6. **إنقاذ تفردات أحمد في المجمع (`is_ahmad_only`):** جرى إنقاذ `271` حديثاً حسّن الهيثمي إسنادها في المجمع بينما ضعّفها الأرنؤوط في المسند لتظهر بوضوح كـ `mukhtalaf` (الهيثمي مقابل الأرنؤوط) بدلاً من ضياعها.

---

## 3. الاستخدام عبر وكيل الذكاء الاصطناعي (`Using with Antigravity AI`)

أسهل وأقوى طريقة لاستخدام المشروع هي الطلب مباشرةً من وكيل **Antigravity** داخل مساحة العمل؛ إذ يقرأ الوكيل تلقائياً:
- **القواعد الدائمة:** [`.agents/rules/GEMINI.md`](./.agents/rules/GEMINI.md) — تُلزم الوكيل في كل محادثة بالمصدر الوحيد `data/sunnah.db`، واكتمال التوثيق، وحياد المختلف فيه، وحصانة الصحيحين، وعزل الموقوف والمقطوع، وبروتوكول منع الهلوسة عند إطلاق الوكلاء الفرعيين.
- **المهارات الثلاث المتخصصة في [`.agents/skills/`](./.agents/skills/):** تُفعَّل تلقائياً حسب نوع طلبك، أو يمكنك تسميتها صراحةً.

### 3.1 متى تستخدم كل مهارة؟

| نوع حاجتك | المهارة المناسبة | قالب البرومبت الجاهز | المخرجات المتوقعة |
| --- | --- | --- | --- |
| سؤال حديثي محدد، مسألة فقهية مركزة، أو جمع حتى `~30` حديثاً | `hadith-quick-search` | [`quick_research_prompt.md`](./.agents/skills/hadith-quick-search/resources/quick_research_prompt.md) | جواب توثيقي مباشر في المحادثة بالمتون المشكولة والمواطن والأحكام والعناقيد |
| بحث استقصائي شامل أو موسوعة موضوعية كاملة (عشرات أو مئات الأحاديث) | `hadith-encyclopedia` | [`encyclopedia_prompt.md`](./.agents/skills/hadith-encyclopedia/resources/encyclopedia_prompt.md) | مجلد مكتمل في `researches/<slug>/` يحوي 4 ملفات (`فهرس MD` + `موسوعة MD` + `JSON` + `HTML تفاعلي`) بعد اجتياز `audit` |
| مراجعة مجلد بحث قائم أو مسودة للتأكد من صحة الأرقام والأحكام وعدم الهلوسة | `hadith-takhrij-audit` | [`audit_prompt.md`](./.agents/skills/hadith-takhrij-audit/resources/audit_prompt.md) | تقرير تدقيق شامل (تطابق الأعداد، وجود كل `hadith_id` في القاعدة، `mukhtalaf <= 3`، العناقيد، ومنع تسرب المقطوع) |

### 3.2 أمثلة طلبات جاهزة للنسخ في المحادثة

#### أ. مثال طلب بحث سريع (`hadith-quick-search`)
```text
استخدم مهارة hadith-quick-search للبحث في data/sunnah.db عن أحاديث:
«الوضوء من لحوم الإبل والصلاة في مباركها»
- الطبقات: 1,2,3
- الموقوف والمقطوع: لا تدرجها
- فعّل توسيع العناقيد (--expand-clusters) واعرض المواطن كاملة ومواضع التخريج المدمجة.
```

#### ب. مثال طلب موسوعة شاملة (`hadith-encyclopedia`)
```text
استخدم مهارة hadith-encyclopedia لبناء موسوعة حديثية شاملة حول:
«أحاديث السواك وآداب الفطرة في السنة النبوية»
- احفظ المخرجات في: researches/siwak/
- الأيقونة: 🌿
- الموقوف والمقطوع: مستبعدان افتراضياً
- أضف بياناً مختصراً (explanation_ar) يربط كل حديث بمحوره، ثم صدّر الملفات الأربعة وشغّل audit وتأكد من نجاحه.
```
> **آلية التوازي الذكية في `hadith-encyclopedia`:**
> - إذا كان عدد المتون الفريدة بعد `batch-extract` أقل من أو يساوي `150` حديثاً: يفرزها الوكيل الرئيسي مباشرةً.
> - إذا تجاوز `150` حديثاً: يوزّع الشرائح (`work/shards/shard_01.json`, `shard_02.json`...) على وكلاء فرعيين بالتوازي باستخدام القالب الإلزامي [`subagent_shard_prompt.md`](./.agents/skills/hadith-encyclopedia/resources/subagent_shard_prompt.md) مع حفظ نتائج كل شريحة في `work/verified/shard_0k.json` (**نقاط حفظ `Checkpointing`** تتيح إعادة أي شريحة متعثرة وحدها).

#### ج. مثال طلب تدقيق بحث قائم (`hadith-takhrij-audit`)
```text
استخدم مهارة hadith-takhrij-audit لتدقيق مجلد البحث researches/siwak/ مقابل data/sunnah.db
وتأكد من تطابق الأعداد، وسلامة المختلف فيه، وفحص عناقيد تعارض الرفع والوقف، وخلوّه من المقطوع.
```

---

## 4. الدليل الكامل لسطر الأوامر (`CLI Reference — scripts/sunnah_cli.py`)

الأداة [`scripts/sunnah_cli.py`](./scripts/sunnah_cli.py) هي الواجهة الموحّدة السريعة فوق `data/sunnah.db`؛ تفتح القاعدة بوضع قراءة فقط آمن للتوازي (`file:...?mode=ro` + `PRAGMA query_only = ON`) ولا تستخدم أي مكتبة خارجية.

### الخيار العام (قبل اسم الأمر الفرعي)
```powershell
py scripts/sunnah_cli.py [--db path/to/sunnah.db] <command> [options]
```
- `--db`: مسار قاعدة البيانات (الافتراضي: `data/sunnah.db`).

---

### 4.1 قواعد كتابة استعلامات `FTS5` العربية (`build_safe_fts_query`)

تقوم دالة `build_safe_fts_query` تلقائياً بتطبيع كلمات البحث العربية **قبل** إرسالها إلى `FTS5` (تحويل `أ إ آ ٱ → ا`، `ى → ي`، `ة → ه`، `ؤ → و`، `ئ → ي`، وحذف التشكيل والتطويل وتوسيع الرموز مثل `ﷺ`)، كما تحمي الاستعلام من أخطاء الأقواس أو علامات التنصيص غير المغلقة.

| الصيغة | المثال | السلوك |
| --- | --- | --- |
| كلمات متعددة *(AND ضمني)* | `"الوضوء لحوم الابل"` | يُعيد المتون التي تحوي جميع الكلمات |
| المنطق البولياني *(أحرف كبيرة)* | `"سواك* OR استاك* OR اراك*"` | يدعم `AND` و`OR` و`NOT` *(يجب كتابتها بأحرف إنجليزية كبيرة)* |
| البحث بالجذر / البادئة (`*`) | `"ابل* OR بعير* OR ناقه*"` | يطابق الكلمة وأي لواحق بعدها (`الإبل`، `أبله`، `بعيراً`...) |
| عبارة حرفية متجاورة (`"..."`) | `'"لحوم الابل"'` | يطابق الكلمتين متتاليتين بالترتيب نفسه |
| تجميع بالأقواس | `"(الوضوء OR توضوا) AND الابل"` | يتحكم بأولوية `AND` و`OR` |
| استبعاد كلمة (`NOT`) | `"الوضوء NOT النوم"` | يستبعد المتون التي تذكر الكلمة المستبعدة |

> **تنبيه PowerShell عند استخدام عبارات حرفية `"..."` داخل الاستعلام:**
> ضع الاستعلام الكلي بين **علامتي تنصيص مفردتين `'...'`** أو اهرب علامات التنصيص الداخلية بـ `\"` حتى لا يزيلها PowerShell، مثلاً:
> ```powershell
> py scripts/sunnah_cli.py search '\"لحوم الابل\"' --limit 10
> # أو في PowerShell 7:
> py scripts/sunnah_cli.py search '"لحوم الابل" OR "مبارك الابل"' --limit 10
> ```

**آلية الترتيب (`BM25` + الطبقة):**
يفهرس `hadiths_fts` ثلاثة أعمدة بأوزان `bm25(hadiths_fts, 10.0, 2.0, 1.0)` وهي:
1. `matn_clean` (وزن `10.0` — أولوية قصوى للمتن)
2. `sahabi_clean` (وزن `2.0` — اسم الصحابي)
3. `chapter_clean` (وزن `1.0` — عنوان الباب)
وتُرتَّب النتائج تصاعدياً حسب **الطبقة (`tier`: `1 → 2 → 3`)** ثم درجة ملاءمة `BM25`.

---

### 4.2 الأوامر الستة التفصيلية

#### 1) `stats` — إحصاءات القاعدة والكتب الـ 14
```powershell
py scripts/sunnah_cli.py stats
py scripts/sunnah_cli.py stats --json
```
- **المخرجات:** حجم القاعدة، عدد الكتب، إجمالي المتون والمواضع، العناقيد (ومنها عناقيد الرفع والوقف)، حجم `dropped_hadiths` وعدد المربوط بمتن صحيح، حجم `dorar_cache`، توزيع الدرجات والأنواع، وجدول تفصيلي بالكتب الـ 14.

---

#### 2) `search` — البحث الفوري (`FTS5 + BM25`)
```powershell
py scripts/sunnah_cli.py search "<query>" [options]
```

| الخيار | القيمة الافتراضية | الوصف |
| --- | --- | --- |
| `query` *(إلزامي)* | — | نص البحث العربي (يدعم `AND/OR/NOT` و`"..."` و`*`). |
| `--tiers` | `1,2,3` | تصفية الطبقات بفواصل، مثلاً `--tiers 1` أو `--tiers 1,2`. |
| `--grades` | `sahih,hasan,mukhtalaf,unknown` | تصفية الدرجات، مثلاً `--grades sahih,hasan` أو `--grades mukhtalaf`. |
| `--include-mawquf` | `False` | تضمين الآثار الموقوفة على الصحابة. |
| `--include-maqtu` | `False` | تضمين الآثار المقطوعة على التابعين والأئمة. |
| `--expand-clusters` | `False` | إرفاق الروايات الشقيقة (`cluster_peers`) وتنبيه تعارض الرفع والوقف (`cluster_has_marfu_mawquf_conflict`) لكل نتيجة تملك `cluster_id`. |
| `--limit` | `30` | الحد الأقصى لعدد النتائج المعادة. |
| `--offset` | `0` | إزاحة التصفح (`Pagination`) لجلب الصفحات التالية. |
| `--out <path.json>` | `None` | حفظ النتيجة الكاملة بصيغة UTF-8 JSON في ملف (مفيد للباحث والوكيل). |
| `--json` | `False` | طباعة كامل النتيجة بصيغة JSON مباشرة على الشاشة. |

**أمثلة عملية مختبَرة:**
```powershell
# بحث مرفوع فقط في الأصول التسعة (صحيح وحسن) مع إرفاق العناقيد وحفظ ملف JSON
py scripts/sunnah_cli.py search "سواك* OR استاك*" --tiers 1 --grades sahih,hasan --expand-clusters --limit 50 --out scratch_siwak.json

# بحث يشمل الموقوفات على الصحابة في المسألة
py scripts/sunnah_cli.py search "المسح الخفين" --include-mawquf --limit 25

# عرض الأحاديث المختلف فيها فقط في موضوع محدد
py scripts/sunnah_cli.py search "القنوت الفجر" --grades mukhtalaf --expand-clusters
```

---

#### 3) `cluster` — فحص عنقود عالمي محدد (`cluster_id`)
```powershell
py scripts/sunnah_cli.py cluster <cluster_id> [--out file.json] [--json]
```
- يعرض **كل** الروايات الشقيقة المرتبطة بالمعرّف `cluster_id` مرتَّبة حسب الطبقة والوزن، ويصنّف العنقود تلقائياً إلى:
  - **`زيادات لفظية مستقلة`** (مثل `gc_04374`: أبو داود `#184` + الترمذي `#81` + أحمد `#18538` في لحوم الإبل).
  - **`تعارض رفع ووقف`** (مثل `gc_05777`: البخاري `#939` و`#6248` ومسلم `#859` مرفوعاً مقابل ابن ماجه `#1099` موقوفاً).

---

#### 4) `batch-extract` — الاستخراج الجماعي وإزالة التكرار والتشريح للشرائح
مصمَّم للموسوعات الشاملة؛ يشغّل عشرات الكلمات المفتاحية في أجزاء من الثانية (`0` استهلاك توكن LLM)، يدمج التكرارات بين الكلمات بـ `hadith_id` واحد مع تسجيل `matched_terms` و`matched_axes`، ويقسّم الناتج إلى شرائح جاهزة للمراجعة الفردية أو الموازية.

```powershell
py scripts/sunnah_cli.py batch-extract --queries work/queries.json --out researches/my_topic/work/ --expand-clusters --shard-size 50
```

| الخيار | القيمة الافتراضية | الوصف |
| --- | --- | --- |
| `--queries <path>` *(إلزامي)* | — | مسار ملف `queries.json`. |
| `--out <dir>` *(إلزامي)* | — | مجلد العمل الذي سيستقبل المخرجات والشرائح. |
| `--tiers` | `1,2,3` | الطبقات المستهدفة. |
| `--grades` | `sahih,hasan,mukhtalaf,unknown` | الدرجات المستهدفة. |
| `--include-mawquf` | `False` | تضمين الموقوفات. |
| `--include-maqtu` | `False` | تضمين المقطوعات. |
| `--expand-clusters` | `False` | إرفاق `cluster_peers` وتنبيه الرفع والوقف في ملفات الاستخراج. |
| `--shard-size` | `50` | عدد الأحاديث في كل شريحة (`shards/shard_01.json`, `shard_02.json`...). |
| `--per-query-limit` | `500` | الحد الأقصى للمطابقات لكل مصطلح بحث مفرد. |

**يدعم `--queries` ثلاث صيغ مرنة لملف `queries.json`:**
```json
// الصيغة 1 (المفضّلة للموسوعات): خريطة محاور -> مصطلحات
{
  "axes": {
    "فضيلة السواك": ["سواك*", "استاك*", "مطهره للفم"],
    "شجر الأراك والسواك عند الوضوء": ["اراك*", "لولا ان اشق"]
  }
}
```
```json
// الصيغة 2: قائمة كائنات (term/query + axis/category)
[
  {"term": "سواك*", "axis": "فضيلة السواك"},
  {"query": "اراك*", "category": "آلة السواك"}
]
```
```json
// الصيغة 3: قائمة نصوص بسيطة
["سواك*", "استاك*", "اراك*"]
```

**الملفات التي يُنشئها `batch-extract` داخل `--out`:**
- `all_extracted.json` — جميع المتون الفريدة المستخرجة (`{"total": N, "hadiths": [...]}`).
- `extraction_stats.json` — إحصاء دقيق (عدد الاستعلامات، الخام مقابل الفريد، عدد الشرائح، التوزيع حسب الكتاب/الدرجة/النوع، وعدد نتائج كل مصطلح).
- `shards/shard_01.json`, `shard_02.json`... — شرائح مقسّمة بانتظام (ويُنظّف أي شرائح قديمة في المجلد تلقائياً).

---

#### 5) `compile` — توليد ملفات الموسوعة الأربعة (`MD + JSON + HTML`)
```powershell
py scripts/sunnah_cli.py compile --data researches/siwak/work/verified_all.json --meta researches/siwak/work/meta.json --out researches/siwak/
```

| الخيار | القيمة الافتراضية | الوصف |
| --- | --- | --- |
| `--data <path>` *(إلزامي)* | — | ملف JSON للبيانات (يقبل قائمة مباشرة، أو مخرج `batch-extract`، أو مخرج `search`, أو `verified_all.json` المحرَّر). |
| `--meta <path>` | `None` | ملف `meta.json` اختياري يضبط العنوان والأيقونة والوصف والمعجم والمحاور. |
| `--out <dir>` *(إلزامي)* | — | المجلد النهائي للموسوعة (مثلاً `researches/siwak/`). |
| `--template <path>` | `.agents/skills/hadith-encyclopedia/resources/encyclopedia_template.html` | قالب HTML المستخدم للتوليد. |

> **ميزة ذكية في `compile`:** إذا كانت الأحاديث تحتوي على `cluster_id` ولم تُرفق بها `cluster_peers` مسبقاً، يتصل `compile` تلقائياً بـ `data/sunnah.db` (بوضع `mode=ro`) ويملأ `cluster_peers` و`cluster_has_marfu_mawquf_conflict` قبل التوليد! كما يرتّب الأحاديث حتمياً حسب `(الطبقة ← رقم الكتاب ← رقم الحديث ← المعرّف)`.

**بنية ملف `meta.json` الاختياري:**
```json
{
  "topic": "أحاديث السواك وآداب الفطرة",
  "slug": "السواك",
  "icon": "🌿",
  "description": "موسوعة حديثية محققة مستخرجة من الكتب الـ 14 المعتمدة.",
  "axes": ["فضيلة السواك", "أوقات استحبابه", "آلة السواك"],
  "lexicon": ["`سواك*`: السواك والاستياك", "`اراك*`: شجر الأراك"]
}
```

**الملفات الأربعة التي يُنشئها `compile` داخل `--out`:**
1. `فهرس_ودليل_البحث.md` — بطاقة الإحصاء العام + جدول الكتب + المعجم/المحاور + روابط الملفات.
2. `موسوعة_<slug>_الشاملة.md` — النص التوثيقي الكامل مصنَّفاً بالكتب والطبقات مع المتن المشكول، الصحابي، الباب، الطبعة، الحكم، البيان (`explanation_ar` إن وُجد)، `takhrij_other_sources`، والروايات الشقيقة في العنقود.
3. `بيانات_<slug>.json` — البيانات المهيكلة الكاملة (`meta`, `stats`, `hadiths`).
4. `موسوعة_وفهرس_<slug>.html` — النسخة التفاعلية المستقلة التي تعمل أوفلاين في أي متصفح.

---

#### 6) `audit` — التدقيق الحتمي ضد الهلوسة ومخالفات المنهج
```powershell
py scripts/sunnah_cli.py audit --dir researches/siwak/
py scripts/sunnah_cli.py audit --dir researches/siwak/ --allow-mawquf --allow-maqtu --json
```

| الخيار | القيمة الافتراضية | الوصف |
| --- | --- | --- |
| `--dir <path>` *(إلزامي)* | — | مجلد البحث المراد تدقيقه. |
| `--allow-mawquf` | `False` | السماح بوجود روايات `mawquf` (وإلا يُعد تسربها خطأً!). |
| `--allow-maqtu` | `False` | السماح بوجود آثار `maqtu` (وإلا يُعد تسربها خطأً!). |
| `--json` | `False` | طباعة تقرير التدقيق بصيغة JSON. |

**ما يتحقق منه `audit` تلقائياً (يعيد رمز خروج `0` عند النجاح و`1` عند وجود أي خطأ):**
1. وجود الملفات الأربعة الأساسية (`فهرس_ودليل_البحث.md`, `موسوعة_*_الشاملة.md`, `بيانات_*.json`, `موسوعة_وفهرس_*.html`).
2. تطابق العدد الدقيق للأحاديث بين `JSON` وعدد العناوين `### N.` في `Markdown` والبيانات المضمَّنة داخل `<script id="sunnah-data">` في `HTML`.
3. خلو ملف `HTML` من أي رمز قالب غير مستبدل (`__TITLE__`, `__SUBTITLE__`, `__INDEX_HTML__`, `__DATA_JSON__`).
4. اكتمال النص والكتاب والموطن لكل حديث، وصحة قيمة `grade_tier` (من القيم الأربع المسموحة فقط؛ `0` ضعيف متفق عليه).
5. التزام كل حديث `mukhtalaf` بوجود مصحّح/محسّن + `1` إلى `3` مضعّفين بحد أقصى (مفصولين بـ `؛`).
6. عدم تسرب أي أثر `mawquf` أو `maqtu` دون تمرير `--allow-mawquf` / `--allow-maqtu`.
7. **فحص منع الاختلاق (`Anti-Hallucination`):** التحقق من وجود **كل `hadith_id`** في البحث فعلياً داخل جدول `hadiths` في `data/sunnah.db`.

---

## 5. التحقق عند الطلب من الدرر السنية (`On-Demand Grading — scripts/dorar_check.py`)

خُصِّصت الأداة [`scripts/dorar_check.py`](./scripts/dorar_check.py) للحالة النادرة التي يصادف فيها الباحث حديثاً محورياً بدرجة **`unknown`** (مثل بعض أحاديث سنن النسائي أو موطأ مالك التي لم يُرَ لها مطابق محكوم في الكتب الـ 14) ويريد معرفة خلاصة أحكام المحدثين عليه من **الموسوعة الحديثية للدرر السنية (`dorar.net`)**.

### الاستخدام والخيارات
```powershell
# 1. التحقق من حديث معيّن برقم معرّفه في القاعدة (hadith_id)
py scripts/dorar_check.py --hadith-id 16514

# 2. التحقق من نص عربي مباشر
py scripts/dorar_check.py --text "نهى رسول الله أن تحلق المرأة رأسها"

# 3. فحص الذاكرة المؤقتة المحلية فقط دون أي اتصال بالإنترنت (أوفلاين 100%)
py scripts/dorar_check.py --hadith-id 16514 --cache-only

# 4. إخراج النتيجة بصيغة JSON مهيكلة
py scripts/dorar_check.py --hadith-id 16514 --json
```

| الخيار | الوصف |
| --- | --- |
| `--hadith-id <int>` | معرّف الحديث في `data/sunnah.db` (لا يُجمع مع `--text`). |
| `--text "<arabic>"` | مقطع متن عربي مباشر (لا يُجمع مع `--hadith-id`). |
| `--cache-only` | قراءة `dorar_cache` فقط دون إرسال أي طلب شبكة. |
| `--json` | طباعة كامل النتيجة (المصدر، حالة الكاش، ملخص الحكم، وأول 5 نتائج محلَّلة) بصيغة JSON. |
| `--db <path>` | مسار قاعدة البيانات (الافتراضي: `data/sunnah.db`). |

### الضمانات البرمجية والعلمية في `dorar_check.py`
- **الكاش الدائم أولاً (`dorar_cache`):** يبحث بالبصمة المطبّعة `matn_hash` داخل جدول `dorar_cache` في `data/sunnah.db`؛ فإذا استُعلم عن المتن سابقاً يُعيد النتيجة فوراً أوفلاين دون استهلاك الشبكة.
- **معدل طلبات مهذّب:** عند الاستعلام من `https://dorar.net/dorar_api.json` يأخذ أول `5–8` كلمات مطبّعة ويفرض مهلة لا تقل عن **`1.5` ثانية** بين الطلبات.
- **عدم المساس بالقاعدة الصافية:** يحفظ النتيجة في `dorar_cache` فقط، **ولا يُعدّل عمود `hadiths.grade_tier` إطلاقاً**؛ ليظل الترجيح وتبنّي الحكم بيد الباحث وحده.

---

## 6. المخرجات والنسخة التفاعلية والقوالب (`Outputs, HTML Viewer & Templates`)

### 6.1 هيكل مجلد البحث النهائي داخل `researches/<slug>/`
عند إنجاز موسوعة عبر `hadith-encyclopedia` أو `sunnah_cli.py compile` تحصل على البنية المنظمة التالية:

```text
researches/<slug>/
├── فهرس_ودليل_البحث.md           # بطاقة الإحصاء العام + توزيع الكتب + المعجم والمحاور
├── موسوعة_<slug>_الشاملة.md      # التوثيق الكامل القابل للتحرير والطباعة والنسخ
├── بيانات_<slug>.json            # البيانات المهيكلة الكاملة لإعادة المعالجة أو التحليل
├── موسوعة_وفهرس_<slug>.html      # تطبيق ويب تفاعلي مستقل يعمل أوفلاين بضغطة زر
└── work/                         # (مجلد عمل مرحلي مستبعد في .gitignore: queries/meta/shards/verified)
```

### 6.2 مزايا عارض الموسوعة التفاعلي (`موسوعة_وفهرس_<slug>.html`)
افتح الملف مباشرةً في أي متصفح (Chrome / Edge / Firefox) **بدون إنترنت وبدون خادم محلي**:
- **ثلاثة أوضاع عرض علوية:** `📊 الفهرس والدليل` | `📜 موسوعة الأحاديث` | `📖 عرض الكل`.
- **شريط شرائح الكتب السريع (`Quick Book Chips`):** ضغطة واحدة على أي كتاب تُظهر أحاديثه فقط مع عداد كل كتاب.
- **بحث فوري غير حساس للتشكيل والهمزات:** يبحث لحظياً في المتن، والصحابي، والباب، واسم الكتاب، ورقم الحديث، والمحاور، والبيان (`explanation_ar`).
- **أربع قوائم تصفية متراكبة:** الكتاب + الطبقة (`T1/T2/T3`) + الدرجة (`صحيح/حسن/مختلف فيه/غير محكوم`) + المحور الموضوعي (`axis`).
- **ثلاثة مفاتيح تصفية دقيقة:**
  - `يحوي روايات شقيقة (cluster_id) فقط`
  - `تعارض رفع ووقف فقط`
  - `إظهار المقطوع إن وُجد`
- **بطاقات ملونة حسب الدرجة:** شريط جانبي ملوَّن لكل درجة + صندوق واضح للمختلف فيه يذكر المصحّح والمضعّفين (بحد أقصى 3) + صناديق قابلة للطي (`<details>`) لـ **`مواضع التخريج المدمجة`** (مع وسم العلاقة `مطابق/مختصر/...` ووسم الشاهد) و**`الروايات الشقيقة في العنقود`**.
- **أداء سريع للموسوعات الضخمة:** عرض تدريجي (`150` بطاقة في الدفعة) مع زر `عرض بقية النتائج` + زر العودة للأعلى + تنسيق جاهز للطباعة (`@media print` يخفي الأشرطة ويطبع المحتوى نظيفاً).

### 6.3 القوالب والموارد المدمجة داخل المهارات (`.agents/skills/*/resources/`)

| الملف داخل المهارة | الوظيفة وكيفية التخصيص |
| --- | --- |
| [`.agents/skills/hadith-encyclopedia/resources/encyclopedia_template.html`](./.agents/skills/hadith-encyclopedia/resources/encyclopedia_template.html) | قالب الـ HTML التفاعلي؛ عدّل ألوانه (متغيرات CSS `:root`) أو خطوطه ومرّره لـ `compile --template`. |
| [`.agents/skills/hadith-encyclopedia/resources/report_index_template.md`](./.agents/skills/hadith-encyclopedia/resources/report_index_template.md) | نموذج جاهز لفهرس بحث تحليلي مخصص إذا أردت تحرير الفهرس يدوياً وإثراءه بمقال تمهيدي. |
| [`.agents/skills/hadith-encyclopedia/resources/encyclopedia_prompt.md`](./.agents/skills/hadith-encyclopedia/resources/encyclopedia_prompt.md) | قالب برومبت جاهز للنسخ في المحادثة لإنتاج موسوعة حديثية كاملة. |
| [`.agents/skills/hadith-encyclopedia/resources/subagent_shard_prompt.md`](./.agents/skills/hadith-encyclopedia/resources/subagent_shard_prompt.md) | قالب تكليف الوكلاء الفرعيين لفحص شرائح الموسوعات الضخمة بالتوازي مع منع الهلوسة. |
| [`.agents/skills/hadith-quick-search/resources/quick_research_prompt.md`](./.agents/skills/hadith-quick-search/resources/quick_research_prompt.md) | قالب برومبت جاهز للنسخ في المحادثة لطلبات البحث السريع. |
| [`.agents/skills/hadith-quick-search/scripts/custom_query_template.py`](./.agents/skills/hadith-quick-search/scripts/custom_query_template.py) | سكربت Python مختصر جاهز لتعديل كلمات البحث والحدود وتشغيل استعلامات SQL/FTS5 مخصصة. |
| [`.agents/skills/hadith-takhrij-audit/resources/audit_prompt.md`](./.agents/skills/hadith-takhrij-audit/resources/audit_prompt.md) | قالب برومبت جاهز للنسخ في المحادثة لتدقيق أي مجلد بحث قائم. |

---

## 7. الاستخدام المباشر لقاعدة البيانات عبر SQL وPython (`Direct DB & Python Usage`)

إذا أردت إجراء تحليلات إحصائية أو استعلامات مخصصة أو ربط `data/sunnah.db` بأدواتك الخاصة (مثل DB Browser for SQLite، أو DBeaver، أو Python)، إليك المرجع الكامل للهيكل.

### 7.1 الجداول الستة في `data/sunnah.db`

| الجدول | عدد الصفوف | الوصف والأعمدة المحورية |
| --- | ---: | --- |
| **`books`** | `14` | `book_id` (PK)، `slug`، `tier` (`1/2/3`)، `authority_weight`، `name_ar`، `edition_ar`، `hadith_count`، `citation_count`، `downloaded_at`. |
| **`hadiths`** | `65,143` | `id` (PK)، `book_id` (FK)، `hadith_num`، `hadith_num_int`، `vol`، `page_num`، `chapter_ar`، `chapter_clean`، `sahabi_name`، `sahabi_clean`، `matn_original`، `matn_clean`، `matn_word_count`، `matn_hash`، `grade_tier`، `grade_authenticated_by`، `grade_weakened_by`، `grade_note_ar`، `narration_type`، `takhrij_other_sources` (JSON)، `ziyadat_json` (JSON)، `cluster_id`. |
| **`hadiths_fts`** | *(فهرس لـ 65,143)* | جدول `FTS5` افتراضي (`content='hadiths'`, `content_rowid='id'`, `tokenize='unicode61 remove_diacritics 2'`) على الأعمدة الثلاثة: `(matn_clean, sahabi_clean, chapter_clean)`. **لا يرى `dropped_hadiths` إطلاقاً.** |
| **`dropped_hadiths`** | `15,881` | جدول الحجر الصحي للضعيف المتفق عليه والموضوع: `book_id`، `hadith_num`، `vol`، `page_num`، `sahabi_name`، `matn_original`، `matn_clean`، `matn_hash`، `narration_type`، `drop_reason`، `grade_note_ar`، `raw_footnote`، `rescue_checked`، `rescued_into_hadith_id` (رقم الحديث البديل الصحيح في `hadiths` إن وُجد لمتنه شاهد صحيح، وإلا `NULL`). |
| **`dorar_cache`** | *(ينمو عند الطلب)* | كاش استعلامات الدرر السنية: `matn_hash` (PK)، `query_snippet`، `dorar_grade`، `dorar_raw_json`، `fetched_at`. |
| **`build_metadata`** | `13` | مفاتيح توثيق البناء والإصدار (`schema_version`, `built_at_utc`, `sqlite_version`, `stage_b_decisions`...). |

**بنية عنصر JSON داخل `takhrij_other_sources` (مثال حقيقي من صحيح مسلم `#597`):**
```json
[
  {
    "book_name": "صحيح مسلم",
    "book_id": 1727,
    "vol": "1",
    "page_num": 419,
    "hadith_num": "597/2",
    "grade_short": "صحيح",
    "relation": "متابعة/إحالة في نفس الكتاب"
  },
  {
    "book_name": "مسند الإمام أحمد",
    "book_id": 25794,
    "vol": "14",
    "page_num": 428,
    "hadith_num": "8834",
    "grade_short": "صحيح",
    "relation": "مطابق"
  }
]
```
*(وعند اختلاف الصحابي يضاف حقل `"sahabi_name"` للصحابي الشاهد).*

**قواعد الأمان عند فتح `data/sunnah.db` برمجياً:**
- افتح القاعدة دائماً بوضع القراءة فقط: `sqlite3.connect("file:data/sunnah.db?mode=ro", uri=True)` مع `PRAGMA query_only = ON;` و`PRAGMA busy_timeout = 30000;`.
- وضع `WAL` يدعم عشرات القراء المتزامنين بلا أي قفل (تم اختباره بـ 16 قارئاً متزامناً × 160 استعلام `FTS5` بمتوسط `17.15 ms` و`0` أخطاء قفل).
- **لا تعدّل صفوف `hadiths` يدوياً** من خارج خط الأنابيب لأن `hadiths_fts` جدول خارجي المحتوى (`external content FTS5`) يتطلب `rebuild` عند أي تعديل.

---

### 7.2 سبع وصفات SQL جاهزة للتنفيذ مباشرةً

#### وصفة 1: بحث `FTS5 + BM25` نظيف (مرفوع وقدسي ومعلق فقط)
```sql
SELECT h.id, b.name_ar, h.hadith_num, h.sahabi_name, h.grade_tier,
       substr(h.matn_original, 1, 120) AS snippet,
       bm25(hadiths_fts, 10.0, 2.0, 1.0) AS score
FROM hadiths_fts
JOIN hadiths h ON h.id = hadiths_fts.rowid
JOIN books b   ON b.book_id = h.book_id
WHERE hadiths_fts MATCH '"لحوم الابل" OR "مبارك الابل"'
  AND h.narration_type IN ('marfu', 'qudsi', 'muallaq')
ORDER BY b.tier ASC, score ASC
LIMIT 20;
```

#### وصفة 2: العثور على حديث برقم كتابه ورقم حديثه (سواءً كان صفاً رئيسياً أو مطوياً في `takhrij_other_sources`!)
```sql
-- مثال: البحث عن مسند أحمد (book_id=25794) رقم 8834 (مطوي داخل صحيح مسلم #597!)
SELECT 'primary' AS hit_type, h.id, b.name_ar, h.hadith_num, h.grade_tier, h.matn_original
FROM hadiths h JOIN books b ON b.book_id = h.book_id
WHERE h.book_id = 25794 AND h.hadith_num = '8834'
UNION ALL
SELECT 'folded_in_takhrij' AS hit_type, h.id, b.name_ar, h.hadith_num, h.grade_tier, h.matn_original
FROM hadiths h
JOIN books b ON b.book_id = h.book_id,
     json_each(h.takhrij_other_sources) je
WHERE json_extract(je.value, '$.book_id') = 25794
  AND json_extract(je.value, '$.hadith_num') = '8834';
```

#### وصفة 3: استعراض عناقيد تعارض الرفع والوقف (`marfu` مقابل `mawquf`)
```sql
SELECT cluster_id,
       COUNT(*) AS members,
       GROUP_CONCAT(DISTINCT narration_type) AS types
FROM hadiths
WHERE cluster_id IS NOT NULL
GROUP BY cluster_id
HAVING SUM(CASE WHEN narration_type IN ('marfu','qudsi','muallaq') THEN 1 ELSE 0 END) > 0
   AND SUM(CASE WHEN narration_type IN ('mawquf','maqtu') THEN 1 ELSE 0 END) > 0
ORDER BY members DESC
LIMIT 20;
```

#### وصفة 4: جرد الأحاديث المختلف فيها (`mukhtalaf`) لكتاب معيّن مع المصحّح والمضعّفين
```sql
SELECT h.id, b.name_ar, h.hadith_num, h.sahabi_name,
       h.grade_authenticated_by, h.grade_weakened_by,
       substr(h.matn_original, 1, 100) AS snippet
FROM hadiths h
JOIN books b ON b.book_id = h.book_id
WHERE h.grade_tier = 'mukhtalaf' AND h.book_id = 1363
LIMIT 15;
```

#### وصفة 5: فحص جنائي في الحجر الصحي (`dropped_hadiths`) لمعرفة سبب استبعاد حديث أو بديله الصحيح
```sql
SELECT d.id AS dropped_id, b.name_ar, d.hadith_num, d.drop_reason,
       d.rescued_into_hadith_id,
       substr(d.matn_original, 1, 90) AS dropped_matn
FROM dropped_hadiths d
JOIN books b ON b.book_id = d.book_id
WHERE d.rescued_into_hadith_id IS NOT NULL
LIMIT 15;
```

#### وصفة 6: مصفوفة توزيع الدرجات داخل كل كتاب من الكتب الـ 14
```sql
SELECT b.tier, b.name_ar,
       SUM(CASE WHEN h.grade_tier = 'sahih' THEN 1 ELSE 0 END) AS sahih,
       SUM(CASE WHEN h.grade_tier = 'hasan' THEN 1 ELSE 0 END) AS hasan,
       SUM(CASE WHEN h.grade_tier = 'mukhtalaf' THEN 1 ELSE 0 END) AS mukhtalaf,
       SUM(CASE WHEN h.grade_tier = 'unknown' THEN 1 ELSE 0 END) AS unknown_cnt,
       COUNT(*) AS total
FROM hadiths h
JOIN books b ON b.book_id = h.book_id
GROUP BY b.book_id
ORDER BY b.tier ASC, b.authority_weight DESC;
```

#### وصفة 7: قراءة نتائج التحقق المخزّنة في `dorar_cache` مربوطة بأحاديث القاعدة
```sql
SELECT h.id, b.name_ar, h.hadith_num, h.grade_tier AS db_grade,
       dc.dorar_grade, dc.fetched_at
FROM dorar_cache dc
JOIN hadiths h ON h.matn_hash = dc.matn_hash
JOIN books b   ON b.book_id = h.book_id
ORDER BY dc.fetched_at DESC;
```

---

### 7.3 تشغيل وتخصيص سكربت Python السريع (`custom_query_template.py`)

يمكنك تشغيل القالب مباشرةً من سطر الأوامر بتمرير الكلمات والخيارات، أو نسخه وتعديل الثوابت أعلى الملف:

```powershell
# تشغيل مباشر من سطر الأوامر وحفظ النتائج في ملف JSON
py .agents/skills/hadith-quick-search/scripts/custom_query_template.py --keywords "ابل* OR بعير* OR ناقه*" --limit 40 --out scratch_camels.json

# تضمين الموقوفات والمقطوعات
py .agents/skills/hadith-quick-search/scripts/custom_query_template.py --keywords "السواك" --include-mawquf --limit 30 --out scratch_siwak_mawquf.json
```

أو استدعاء دوال المحرك مباشرةً من أي سكربت Python خاص بك:
```python
from scripts.sunnah_cli import search_hadiths, fetch_cluster, get_db_stats

res = search_hadiths("السواك", tiers=[1, 2], grades=["sahih", "hasan"], expand_clusters=True, limit=10)
print(f"Found {res['total_returned']} hits in {res['elapsed_ms']} ms")
for h in res["results"]:
    print(h["book_name"], h["hadith_num"], "->", h["matn_original"][:80])
```

---

## 8. خريطة ملفات ومجلدات المشروع (`Project Structure Map`)

```text
البحث_العلمي/
├── README.md                                 # واجهة البدء السريع من صفحة واحدة للمستخدم
├── HOW_TO_USE.md                             # هذا الدليل التشغيلي الشامل لاستخدام المشروع وقاعدة البيانات
├── .gitignore                                # يستبعد الملفات الخام الضخمة والمؤقتة وresearches/*/work/
├── .agents/
│   ├── rules/GEMINI.md                       # القواعد العلمية الـ 5 + بروتوكول منع الهلوسة (بالعربية وتنسيق RTL)
│   └── skills/                               # 3 مهارات مستقلة تضم كل منها قوالبها في resources/ وscripts/
│       ├── hadith-quick-search/              # SKILL.md + resources/quick_research_prompt.md + scripts/custom_query_template.py
│       ├── hadith-encyclopedia/              # SKILL.md + resources/(encyclopedia_prompt, subagent_shard_prompt, report_index_template, encyclopedia_template.html)
│       └── hadith-takhrij-audit/             # SKILL.md + resources/audit_prompt.md
├── data/
│   ├── sunnah.db                             # ✅ قاعدة البيانات الإنتاجية النهائية (183.42 MB, WAL + FTS5)
│   ├── raw/                                  # (محلي ومستبعد بـ .gitignore) ملفات turath.io الخام للكتب الـ 14
│   ├── staged/                               # (محلي ومستبعد بـ .gitignore) مخرجات Stage A المعتمدة (14/14)
│   └── stage_b/                              # (محلي ومستبعد بـ .gitignore) نقاط حفظ Stage B
├── researches/                               # هنا تُحفظ جميع بحوثك وموسوعاتك النهائية (researches/<slug>/)
├── scripts/
│   ├── sunnah_cli.py                         # ✅ الأداة الرئيسية للاستعلام والتصدير والتدقيق (6 أوامر)
│   ├── dorar_check.py                        # ✅ التحقق عند الطلب من الدرر السنية مع dorar_cache
│   └── pipeline/                             # خط أنابيب بناء data/sunnah.db للمطورين
│       ├── download_books.py                 # تحميل الكتب الـ 14 من turath.io
│       ├── common_models.py                  # نماذج البيانات والـ DDL الموحّد لـ sunnah.db
│       ├── common_arabic.py                  # التطبيع العربي وتجريد الأسانيد وقواعد الأحكام
│       ├── base_parser.py / local_dedupe.py / book_gate_runner.py
│       ├── parsers/                          # محلّلات الكتب الـ 14 (p_*.py)
│       ├── diagnostics/                      # سكربتات فحص ومعايرة الكتب الـ 14 وStage B (17 سكربتاً)
│       ├── resolve_kinship_sahabi.py         # مرحلة B0 لحلّ صلات القرابة المجرّدة
│       ├── global_grading.py                 # مرحلة B2 (محرك الأحكام + حصانة الصحيحين + إنقاذ المجمع)
│       ├── global_dedupe.py                  # مرحلة B3 (الدمج الصارم + حاجز الانجراف + العنقدة)
│       └── global_merge_and_build.py         # مرحلة B4 (البناء الذرّي لـ data/sunnah.db + التقرير)
├── docs/                                     # التوثيق المرجعي للباحث والمطور (الرحلة، القرارات، المنهج، وإعادة البناء)
│   ├── README.md                             # بوابة التوثيق ومسارات القراءة
│   ├── 01_PROJECT_JOURNEY_AND_DECISIONS.md   # رحلة المشروع وسجل القرارات المعمارية والعلمية (ADR)
│   ├── 02_SCHOLARLY_METHODOLOGY.md           # المنهج العلمي والضوابط الحديثية
│   ├── 03_CORPUS_AND_14_BOOKS_REPORT.md      # دليل الكتب الـ 14 وتحديات تحليلها
│   ├── 04_ARCHITECTURE_AND_SCHEMA.md         # المعمارية النهائية ومخطط SQLite DDL الموحّد
│   ├── 05_REBUILD_AND_EXTENDING_GUIDE.md     # دليل إعادة البناء من الصفر وإضافة كتب جديدة
│   ├── 06_QUALITY_AND_ACCEPTANCE_REPORT.md   # التقرير الختامي وبوابات القبول 1–5
│   ├── corpus_manifest.json                  # قائمة الكتب الـ 14 المعتمدة (JSON)
│   ├── reports/                              # تقارير اعتماد الكتب الـ 14 وتقارير Stage B وتقارير البنية (structure/)
│   └── reference/                            # السجلات التاريخية الأصلية للقرارات والبرومبتات والمواصفات
└── tests/                                    # حزمة الاختبارات الآلية الكاملة (57 اختباراً)
    ├── test_unit_rules.py                    # 47 اختباراً: قواعد التطبيع + Stage A (14 كتاباً) + B0–B3
    ├── test_db_gates.py                      # 4 بوابات ذهبية على data/sunnah.db (تزامن 16 قارئاً، نظافة، قواعد، حالات ذهبية)
    └── test_cli_and_templates.py             # 6 اختبارات: CLI + Dorar أوفلاين + HTML + المهارات ومواردها وGEMINI.md
```

> **ملاحظة حول `docs/`:** يجمع [`docs/README.md`](./docs/README.md) كامل الرحلة وسجل القرارات والمنهج ودليل إعادة البناء في 7 ملفات حديثة، مع الاحتفاظ بالتقارير الفردية في `docs/reports/` والسجلات التاريخية الأصلية في `docs/reference/`.

---

## 9. الاختبارات والصيانة وإعادة البناء (`Testing, Maintenance & Rebuilding`)

### 9.1 تشغيل الاختبارات الآلية (`57 / 57 OK`)

```powershell
# تشغيل جميع الاختبارات الثلاثة كاملة (~14 ثانية)
py -m unittest -v tests.test_cli_and_templates tests.test_db_gates tests.test_unit_rules

# تشغيل بوابات قاعدة البيانات فقط (~2.5 ثانية)
py -m unittest -v tests.test_db_gates

# تشغيل اختبارات CLI والقوالب والمهارات فقط (~1.5 ثانية)
py -m unittest -v tests.test_cli_and_templates
```

### 9.2 إعادة بناء قاعدة البيانات `data/sunnah.db` (عند التعديل أو التحديث)

> البناء **ذرّي وآمن (`Atomic Build`)**: يُنشئ الملف الجديد في `data/sunnah.db.building` ثم يستبدله بـ `data/sunnah.db` دفعة واحدة بعد اكتمال `FTS5` و`PRAGMA integrity_check = ok`؛ فلا تتلف القاعدة أبداً إذا انقطع التشغيل.

```powershell
# 1. إعادة بناء سريعة من نقاط حفظ Stage B في ~5 ثوانٍ (تعيد توليد data/sunnah.db + التقرير)
py -m scripts.pipeline.global_merge_and_build --from-checkpoints

# 2. إعادة تشغيل Stage B بالكامل (B2 الأحكام -> B3 الدمج والعنقدة -> B4 بناء القاعدة)
py -m scripts.pipeline.global_merge_and_build --full

# 3. إعادة تحليل واعتماد كتاب واحد فقط من Stage A (مثلاً صحيح البخاري 1681)
py -m scripts.pipeline.book_gate_runner --book 1681

# 4. (نادر) إعادة تشغيل تنقية صلات القرابة B0 ومعايرة B1 قبل --full
py -m scripts.pipeline.resolve_kinship_sahabi
py -m scripts.pipeline.diagnostics.inspect_stage_b_preflight

# 5. (نادر — مرة واحدة فقط) إعادة تحميل الكتب الـ 14 الخام إلى data/raw/
py -m scripts.pipeline.download_books
```

> **تنبيه عند استخدام Git:** ملفات `data/raw/`, `data/staged/`, `data/stage_b/`, `data/*.db*`, و`researches/*/work/` مستبعدة تلقائياً في [`.gitignore`](./.gitignore) لصِغر حجم المستودع، بينما تُحفظ السكربتات والقوالب والمهارات والاختبارات والموسوعات النهائية في `researches/<slug>/` بسهولة.

---

## 10. استكشاف الأخطاء وحلّها (`Troubleshooting & FAQ`)

### 1. لماذا لم يظهر حديث أعرفه في نتائج `sunnah_cli.py search`؟
تحقّق من الأسباب الأربعة بالترتيب:
1. **هل هو موقوف على صحابي أم مقطوع على تابعي؟**
   النظام يُخفي `mawquf` و`maqtu` افتراضياً؛ أعد البحث مع `--include-mawquf` أو `--include-maqtu`.
2. **هل طُوي داخل كتاب أعلى طبقة؟**
   الحديث المكرر حرفياً في مسند أحمد أو المستدرك أو ابن خزيمة يُطوى داخل `takhrij_other_sources` للحديث الممثِّل في الصحيحين أو السنن (استخدم [الوصفة 2 في القسم 7.2](#وصفة-2-العثور-على-حديث-برقم-كتابه-ورقم-حديثه-سواءً-كان-صفاً-رئيسياً-أو-مطوياً-في-takhrij_other_sources) للعثور على أي رقم حديث مطوي فوراً).
3. **هل هو ضعيف متفق عليه ومُعزول في الحجر الصحي؟**
   ابحث عنه في جدول `dropped_hadiths` (انظر [الوصفة 5](#وصفة-5-فحص-جنائي-في-الحجر-الصحي-dropped_hadiths-لمعرفة-سبب-استبعاد-حديث-أو-بديله-الصحيح)) وستجد سبب عزله `drop_reason` وهل له متن بديل صحيح في `rescued_into_hadith_id`.
4. **هل اختلفت صيغة الكلمة (جمع/تصريف)؟**
   استخدم البادئة `*` والمرادفات بـ `OR` (مثلاً `"سواك* OR استاك* OR يستن*"` بدلاً من `"السواك"` وحدها).

### 2. خطأ `Empty FTS5 query` أو نتائج أقل عند استخدام عبارات مقتبسة في PowerShell
PowerShell يجرّد علامات التنصيص المزدوجة أحياناً قبل وصولها إلى Python. استعمل علامات تنصيص مفردة خارجياً ومزدوجة داخلياً، أو `\"`:
```powershell
py scripts/sunnah_cli.py search '\"الاعمال بالنيات\"' --limit 5
```

### 3. فشل أمر `sunnah_cli.py audit`
اقرأ سطور `[ERROR]` المباشرة في المخرج؛ أكثر الأسباب شيوعاً:
- **تسرب موقوف/مقطوع:** إذا كان البحث يتعمد تضمين الموقوف أو المقطوع مرّر `--allow-mawquf` أو `--allow-maqtu`.
- **تفاوت الأعداد بين JSON وMarkdown وHTML:** أعد تشغيل `py scripts/sunnah_cli.py compile` بعد أي تعديل يدوي على `verified_all.json` (لا تعدّل ملف `HTML` أو `MD` يدوياً فتكسر التطابق).
- **وجود `hadith_id` غير موجود في `data/sunnah.db`:** يعني وجود اختلاق أو تعديل خاطئ في المعرّف — صحّحه بالرجوع إلى القاعدة.

### 4. رسالة قفل قاعدة البيانات عند تشغيل `dorar_check.py`
عمليات القراءة (`sunnah_cli.py`) لا تقفل القاعدة أبداً (`mode=ro`)، أما `dorar_check.py` فيكتب في جدول `dorar_cache` عند أول استعلام؛ لذا تأكد من عدم وجود برنامج تصفح SQLite مفتوح على `data/sunnah.db` في حالة تعديل (`Write Transaction`) غير محفوظة.

### 5. كيف أعرف إن كان البحث يتضمن أحاديث `unknown` تحتاج مراجعة؟
افتح `فهرس_ودليل_البحث.md` أو بطاقة `extraction_stats.json` أو فلتر **«غير محكوم — يُراجع»** في ملف `HTML` التفاعلي؛ وإن وجدت حديثاً محورياً ضمنها شغّل:
```powershell
py scripts/dorar_check.py --hadith-id <hadith_id>
```
وسيُحفظ جوابه للأبد في `dorar_cache` دون تغيير حكم القاعدة الأصلية.

### 6. ملاحظة حول حدّ السرعة (`< 50ms`) في اختبار التزامن `test_gate1`
يقيس الاختبار `test_gate1_wal_integrity_and_16_concurrent_readers` متوسط زمن 160 استعلام `FTS5` متزامناً عبر 16 قارئاً بحدّ `50ms`. عند تشغيل الجهاز على **وضع توفير البطارية** أو تحت ضغط CPU/قرص في الخلفية قد يرتفع المتوسط مؤقتاً إلى `~65ms` رغم سلامة `WAL` و`integrity_check=ok` و`0` أخطاء قفل؛ أعد تشغيل `py -m unittest -v tests.test_db_gates` عند خفّة الحمل أو على الطاقة المباشرة.

---

> **ملخص المرجع السريع:**
> - **للبحث عبر الذكاء الاصطناعي:** اطلب مباشرةً في المحادثة باستخدام `hadith-quick-search` أو `hadith-encyclopedia` أو `hadith-takhrij-audit` (أو انسخ أحد القوالب من `.agents/skills/*/resources/` أو [`README.md`](./README.md)).
> - **للبحث من الطرفية:** `py scripts/sunnah_cli.py <stats|search|cluster|batch-extract|compile|audit>`.
> - **للتحقق من حديث `unknown`:** `py scripts/dorar_check.py --hadith-id <id>`.
> - **للتحقق من صحة النظام بالكامل:** `py -m unittest -v tests.test_cli_and_templates tests.test_db_gates tests.test_unit_rules`.
