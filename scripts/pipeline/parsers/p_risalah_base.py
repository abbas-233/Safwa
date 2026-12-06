"""Shared Wave-2 parser infrastructure for Dar al-Risalah al-Alamiyyah editions
edited by Shu'ayb al-Arna'ut and his team:
  - 117359: Sunan Abi Dawud (caret markers: (^1))
  -  98138: Sunan Ibn Majah (paren markers: (1))
  -   1363: Jami' al-Tirmidhi (caret markers: (^1))
  -  25794: Musnad Ahmad (paren markers: (1))

Provides:
  1. Safe page splitting across '_________' and fallback '<hr>' (preserving decorative <hr>).
  2. Volume cover/copyright page skipping and printed dot-filler ('. . . .') stripping.
  3. Multi-page footnote stitching across '=' and unmarked continuations with marker mapping.
  4. Scholarly Shu'ayb al-Arna'ut verdict selection & classification with strict
     'mukhtalaf' vs 'daif_consensus' boundaries (stopping before 'وفي الباب عن').
"""
from __future__ import annotations

from dataclasses import dataclass, field
import html
import re
from typing import Iterable, Literal

from scripts.pipeline.common_arabic import (
    ARABIC_CHAR_MAP,
    clean_raw_markup,
    normalize_ar,
    strip_diacritics,
)
from scripts.pipeline.common_models import GradeTier

MarkerStyle = Literal["caret", "paren"]

UNDERSCORE_SEP_RE = re.compile(r"\n\s*_{5,}\s*(?:\n|$)")
HR_TAG_RE = re.compile(r"<hr\s*/?>", re.IGNORECASE)
DOT_FILLER_LINE_RE = re.compile(r"(?m)^\s*(?:[\.…]\s*){4,}\s*$")
TITLE_SPAN_TAG_RE = re.compile(r"<span\b[^>]*>.*?</span>", re.DOTALL | re.IGNORECASE)

# Footnote start marker patterns
FN_CARET_START_RE = re.compile(
    r"(?m)^\s*(?:\(\^([٠-٩0-9]{1,2})\)|"
    r"(?:\(([٠-٩0-9]{1,2})\)|\(([١1])[١1])"
    r"(?=\s+(?:إسناد|حديث|رجاله|صحيح|حسن|ضعيف|أثر|موقوف|مرسل|قوله|قال|في |مقالة|هذا )))"
)
FN_PAREN_START_RE = re.compile(r"(?m)^\s*\(([٠-٩0-9]{1,2})\)\s*")

BODY_CARET_MARKER_RE = re.compile(r"\(\^([٠-٩0-9]{1,2})\)")
BODY_TYPO_PAREN_MARKER_RE = re.compile(r"\(([٠-٩0-9]{1,2})\)")
QURAN_BLOCK_RE = re.compile(r"﴿[^﴾]*﴾")

# Editorial / manuscript / lexical footnote openers (NOT hadith grading verdicts)
EDITORIAL_FN_OPEN_RE = re.compile(
    r"^(?:مقاله ابي داود|مقالتا ابي داود|قول ابي داود|قول ابي عبد الله|قول ابن ماجه|"
    r"هذا التبويب|التبويب|قوله|المثبت من|جاء في|زاد في|زيد هنا|من قوله|كذا في|هكذا في|"
    r"اي |اي:|سقط من|سقطت |لم يرد في|لم يرد هذا الحديث|وقع في|وقع بعد هذا في|الزياده من|"
    r"زياده ابي الحسن|هذا العنوان|العنوان|ما بين الحاصرتين|ما بين حاصرتين|لفظه? :?\"|اقحم |"
    r"تأخر هذا الباب|تاخر هذا الباب|من هذه اللفظه|ضبب فوقها|لم يذكر الاسناد في|"
    r"في \((?:ظ|ق|ص|س|م|عس|ل|ح|ب|د|ذ|ا|ك|هـ|ع|ط|ر)[^\)]{0,8}\)|"
    r"في اصولنا|في الاصول|في مطبوعه|في النسغ|في النسخ|في نسخه|في احدي|في طبعه|"
    r"في الاصل|في المطبوع|في بعض|في روايه|في هامش|علي هامش|علي حاشيه|في حاشيه|اصولنا الخطيه|"
    r"\"[^\"]{1,50}\"\s*(?:سقط|ليست|ليس|لم ترد|في \(|تصحف|تحرف|تكرر)|"
    r"قول المصنف|يعني |المراد |يريد |بضم |بفتح |بكسر |بتشديد |بتخفيف |ضبط |ضبطت |"
    r"كذا |هكذا |هذا الباب|الترجمه|هذه الترجمه|هذه الزياده|الضمير|"
    r"سلفت ترجم|تقدمت ترجم|تقدم شرح|سلف شرح|مضي شرح|"
    r"قال الخطابي|وقال الخطابي|قال ابن الاثير|قال النووي|قال ابن حجر|قال المنذري|"
    r"قال الشارح|قال ابو عبيد|قال القاري|قال البغوي|قال الازهري|قال الجوهري|قال السيوطي|"
    r"قال السندي|قال ابن قتيبه|قال الاصمعي|قال ابو منصور|قال ابن سيده|قال ابن فارس|"
    r"قال ابن دريد|قال في انجاح|وفي النهايه|في النهايه|النهايه|اللسان|لسان العرب|القاموس|"
    r"المصباح|ساقط من|ليس في|لم تقع|وقع عند|تفسير|المعني|معناه|اصله|واصله|جمع |واحده |"
    r"واحدها |ومعني |والصواب|الصواب|تحرفت|تحرف|تصحفت|تصحف|مثبته في|اثبتناه|اثبتناها|"
    r"هذه الفقره|الجمله|ما بين المعقوفتين|المعقوفتان|ترجمه الباب|زاد ابن|الحق في نسخه|"
    r"روايه |سلف تخريج|اخرجه |وهو في |اخرج |وكذا رواه |سياتي برقم|بعد هذا في|"
    r"ورد هذا (?:الحديث|الاسناد) في|جاء هذا (?:الحديث|الاسناد) في|وقع هذا (?:الحديث|الاسناد) في|"
    r"هذا الحديث من روايه|هذا الحديث من المطبوع|هذا الحديث من زوائد|هذا من زوائد|هذا من زرائد|"
    r"هذا الاثر والذي بعده من زيادات|هذا الاسناد من زيادات|هذا الاسناد من \(|هذا الاسناد ليس في|"
    r"هذا الاسناد اختلفت فيه|هذا الخبر عن الامام|حديث [^\.]{2,35} سياتي|حديث [^\.]{2,35} اخرجه|"
    r"اسناد [^\.\n]{2,35}(?:لم يرد|ليس في)|طريق [^\.\n]{2,35}(?:ليس في|لم يرد)|"
    r"ننبيه:|تنبيه:|القائل هو|القائل:|هو ابن |وهو ابن |هو ابو |وهو ابو |هو الضحاك|"
    r"هو صله|هو خالد|هو اسماعيل|هي الارغفه|كلمه |موضع|هذه المقاله)"
)

# Explicit grading-verdict opener signal (used to pick the verdict footnote among multiple markers)
VERDICT_OPEN_SIGNAL_RE = re.compile(
    r"^(?:اسناده|اسناداه|اسانيده|اسناد |الاسناد الاول|اساده|اسناه|اسداده|اناده|اسئاده|"
    r"حديث |حديثه |حديثان |حيث |متن الحديث|متنه |الحديث متنه|اصل الحديث|خبر صحيح|"
    r"القطعه الاولي|القسم الاول|الشطر الاول|بعضه صحيح|موقوفه صحيح|"
    r"هذا الحديث (?:له|والذي|رجاله)|للحديث (?:اسنادان|ثلاثه|اربعه)|في الحديث اسنادان|الحديث باسناده|"
    r"صحيح|حسن|ضعيف|رجاله|رجله|رجال اسناده|اثر |الاثر |موقوف|مقطوع|مرسل|"
    r"منكر|موضوع|شاذ|باطل|مضطرب|معلول|معل\b|معضل|منقطع|لا يصح|لم يصح|قوي|جيد|سنده|"
    r"في اسناده|في سنده|المرفوع منه|الموقوف منه|الصحيح وقفه|الصحيح ارساله|محتمل للتحسين|"
    r"انظر ما قبله|انظر تخريج|انظر الحديث|انظر التعليق|كالذي قبله|كسابقه|تقدم برقم|"
    r"تقدم تخريجه|تقدم الكلام|مضي برقم|سلف برقم|سلف تخريج|ياتي تخريجه|سياتي برقم|"
    r"هو مكرر|وهو مكرر|الاسناد مكرر|مكرر\s*\(|مكرر\s+(?:ما قبله|سابقه|الذي قبله)|"
    r"هذا اسناد|وهذا اسناد|هذا حديث|وهذا حديث|هذا الاثر|هذا اثر|وهذا الاثر|"
    r"هو صحيح|وهو صحيح|هو حسن|وهو حسن|هو ضعيف|وهو ضعيف|هو كما قال المؤلف|هو باسناد سابقه|"
    r"اسناد حسن|اسناد صحيح|اسناد ضعيف|اسناد قوي|اسناد جيد|لا باس باسناده|صالح)"
)

# Normalize known Turath OCR typos in Shu'ayb al-Arna'ut's verdict phrases
VERDICT_OCR_FIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bاسناده\s+صح[حع][حع]?\b"), "اسناده صحيح"),
    (re.compile(r"\bاسناده\s+صيحح\b"), "اسناده صحيح"),
    (re.compile(r"\bاسناده\s+صرح\b"), "اسناده صحيح"),
    (re.compile(r"\bاسناده\s+صح\b"), "اسناده صحيح"),
    (re.compile(r"\bاسناد\.\s*صحيح\b"), "اسناده صحيح"),
    (re.compile(r"\bاسناده?\.\s*ضعيف\b"), "اسناده ضعيف"),
    (re.compile(r"\bاستناده\b"), "اسناده"),
    (re.compile(r"\bاسناه\b"), "اسناده"),
    (re.compile(r"\bاسداده\b"), "اسناده"),
    (re.compile(r"\bاناده\b"), "اسناده"),
    (re.compile(r"\bاس[ئي]اده\b"), "اسناده"),
    (re.compile(r"\bاسناد\s*(?:5|٥|هـ?)\s*(?=صحيح|حسن|ضعيف|قوي|جيد)"), "اسناده "),
    (re.compile(r"\bاسناد\s+صح[حع][حع]?\b"), "اسناد صحيح"),
    (re.compile(r"\bاسناء\s+صحيح\b"), "اسناده صحيح"),
    (re.compile(r"\bاساده\s+صحيح\b"), "اسناده صحيح"),
    (re.compile(r"\bاسناده\s+قري\b"), "اسناده قوي"),
    (re.compile(r"\bاسناده\s+لضعف\b"), "اسناده ضعيف لضعف"),
    (re.compile(r"\bاسناده\s+ضعيفا\b"), "اسناده ضعيف"),
    (re.compile(r"\bاسنادات\s+صحيحان\b"), "اسناداه صحيحان"),
    (re.compile(r"\bصحيج\b"), "صحيح"),
    (re.compile(r"\bحديث\s+صح[حع][حع]?\b"), "حديث صحيح"),
    (re.compile(r"\bحديث\s+صيحح\b"), "حديث صحيح"),
    (re.compile(r"\bحيث\s+صحيح\b"), "حديث صحيح"),
    (re.compile(r"\bاثر\s+صح[حع][حع]?\b"), "اثر صحيح"),
    (re.compile(r"\bصحح\s+لغيره\b"), "صحيح لغيره"),
    (re.compile(r"\bصحح\s+موقوفا\b"), "صحيح موقوفا"),
    (re.compile(r"\bحديت\b"), "حديث"),
    (re.compile(r"\bاشاده\b"), "اسناده"),
    (re.compile(r"\bاسناده\s+ضيف\b"), "اسناده ضعيف"),
    (re.compile(r"\bاسناده\s+ض[جده]ف\b"), "اسناده ضعيف"),
    (re.compile(r"\bاسناده\s+ضعف\b"), "اسناده ضعيف"),
    (re.compile(r"\bاسناد\s+ضيف\b"), "اسناد ضعيف"),
    (re.compile(r"\bاسناد\s+ض[جده]ف\b"), "اسناد ضعيف"),
    (re.compile(r"\bرجاله\s+ثقاث\b"), "رجاله ثقات"),
    (re.compile(r"\bرجاله\s+ثفات\b"), "رجاله ثقات"),
    (re.compile(r"\bرجله\s+ثقات\b"), "رجاله ثقات"),
    (re.compile(r"\bيقاتل\s+رجال\b"), "ثقات رجال"),
    (re.compile(r"\bمحتمل\s+لتحسين\b"), "محتمل للتحسين"),
    (re.compile(r"\bصحيح\s+اسناده\s+البوصيري\b"), "صحح اسناده البوصيري"),
    (re.compile(r"\bبر\s+قم\b"), "برقم"),
)

# Opening verdict patterns (checked on normalized first sentence)
SAHIH_OPEN_RE = re.compile(
    r"^(?:اسناده صحيح|اسناده (?:الاول|الثاني|المتصل|متصل) صحيح|"
    r"اسناداه[^\.]{0,45}صحيحان|اسانيده (?:صحيحه|صحاح)|اسناد صحيح|"
    r"الاسناد الاول صحيح|اسناد احمد صحيح|اسناد الموصول منه صحيح|"
    r"اسناده (?:الي|من جهه|من طريق|عن|باثبات) [^\.]{2,65} (?:صحيح|قوي)|"
    r"اسناد (?:هذا (?:الحديث|الاثر)|حديث [^\.]{2,35}|[^\.]{2,35}) صحيح|"
    r"حديث صحيح|حديثه صحيح|حديثان صحيحان|الحديث صحيح|حديث قوي|حديث جيد|"
    r"حديث [^\.]{2,35} (?:منه )?صحيح|الحديث باسناده الثاني صحيح|"
    r"متن الحديث صحيح|متنه صحيح|الحديث متنه صحيح|اصل الحديث صحيح|مرفوعه صحيح|موقوفه صحيح|خبر صحيح|"
    r"بعضه صحيح|القسم الاول منه صحيح|"
    r"المرفوع منه[^\.]{0,90}صحيح|الموقوف منه[^\.]{0,60}صحيح|القطعه الاولي منه صحيحه|"
    r"صحيح لغيره|صحيح بطرقه|صحيح بما قبله|صحيح بشواهده|صحيح لشواهده|صحيح علي شرط|"
    r"صحيح موقوفا|صحيح مقطوعا|صحيح دون|صحيح|"
    r"اثر اسناده صحيح|اثر صحيح|الاثر صحيح|هذا الاثر صحيح|وهذا الاثر صحيح|هذا اثر صحيح|"
    r"موقوف رجاله ثقات|مقطوع رجاله ثقات|"
    r"اسناده قوي|اسناد قوي|اسناده جيد|اسناد جيد|اسناده علي شرط|"
    r"سنده صحيح|سنده قوي|سنده جيد|"
    r"هو صحيح|وهو صحيح|هذا حديث صحيح|هذا اسناد صحيح)"
    r"(?:\b|$)"
)
# Exclude false sahih matches like "الصحيح وقفه" or "الصحيح ارساله" or "صحيح البخاري"
SAHIH_OPEN_EXCLUDE_RE = re.compile(
    r"^(?:الصحيح وقفه|الصحيح ارساله|صحيح البخاري|صحيح مسلم|صحيح ابن )"
)
# Matn invalidation right after "إسناده صحيح" ONLY (never invalidates 'حديث صحيح' / 'صحيح لغيره'
# and never triggers on 'وهذا إسناد رجاله ثقات لكنه مرسل'!)
SAHIH_MATN_INVALIDATED_RE = re.compile(
    r"(?:لكن\s+(?:متنه|هذا\s+الحديث|الحديث)\s*(?:شاذ|منكر|معلول|وهم|خطا|باطل|مضطرب)|"
    r"الا\s+ان\s+(?:متنه|الحديث)\s*(?:شاذ|منكر|معلول)|"
    r"لكنه\s+(?:شاذ|منكر|معلول|باطل))"
)

HASAN_OPEN_RE = re.compile(
    r"^(?:اسناده حسن|اسناده (?:الاول|الثاني) حسن|اسناداه حسنان|اسناد حسن|"
    r"اسناده (?:الي|من جهه) [^\.]{2,45} حسن|اسناد [^\.]{2,40} حسن|"
    r"حديث حسن|حديثه حسن|متن الحديث حسن|اصل الحديث حسن|مرفوعه حسن|"
    r"المرفوع منه[^\.]{0,55}حسن|القطعه الاولي منه حسنه|"
    r"الشطر الاول(?:\s+منه|\s+من الحديث)?\s+(?:حسن|محتمل للتحسين)|"
    r"حسن لغيره|حسن بطرقه|حسن بشواهده|حسن موقوفا|حسن مقطوعا|حسن دون|حسن صحيح|حسن غريب|حسن|"
    r"اثر اسناده حسن|اثر حسن|الاثر حسن|هذا الاثر حسن|وهذا الاثر حسن|اثر لا باس به|"
    r"هذا الاثر اسناده (?:حسن|محتمل للتحسين)|هذا اثر [^\.]{2,40}واسناده محتمل للتحسين|"
    r"اسناده محتمل للتحسين|حديث محتمل للتحسين|محتمل للتحسين|"
    r"اسناده قابل للتحسين|حديث قابل للتحسين|قابل للتحسين|"
    r"اسناده صالح|لا باس باسناده|سنده حسن|هو حسن|وهو حسن|"
    r"هذا حديث حسن|هذا اسناد حسن|صالح)"
    r"(?:\b|$)"
)

RIJAL_THIQAT_OPEN_RE = re.compile(
    r"^(?:(?:الاثر|اثر|هذا الاثر|هذا الحديث|حديث|هذا اسناد|وهذا اسناد|اسناده|سنده|اسناد الموصول منهما)\s+)?"
    r"(?:رجاله? ثقات|رجاله الي [^\.]{2,35} ثقات|رجال اسناده ثقات|حديث [^\.]{2,25} رجاله ثقات|"
    r"رجاله? رجال الصحيح|رجاله? رجال الشيخين|رجاله? موثقون|رجاله لا باس بهم)\b"
)
RIJAL_DEFECT_RE = re.compile(
    r"(?:مرسل|ارساله|ارسال|منقطع|انقطاع|معضل|شاذ|منكر|معلول|اعل\b|اعله|عله\b|"
    r"اضطراب|مضطرب|ضعيف|اخطا|وهم\b|وهمين|مدلس|عنعنه|عنعن|خولف|"
    r"لم يثبت له سماع|مختلف في سماعه|مخلف في سماعه|لم يسمع|لم يدرك|"
    r"مخالف لما|الوقف اصح|الموقوف اصح|الصحيح وقفه|غير محفوظ|لا يصح)"
)
RIJAL_RESOLVED_RE = re.compile(
    r"(?:وقد اثبت سماع|قد اثبت سماع|وقد صرح بالتحديث|قد صرح بالتحديث|"
    r"فانتفت شبهه تدليسه|المرفوع هو الراجح|ورفعه هو الراجح|وصله هو الراجح|وهو الراجح)"
)

WEAK_OPEN_RE = re.compile(
    r"^(?:اسناده ضعيف|اسناد ضعيف|اسانيده ضعيفه|اسناده فيه ضعف|اسناد فيه ضعف|اسناده فيه انقطاع|اسناده فيه لين|"
    r"اسناده من طريق [^\.]{2,55} ضعيف|اسناده موصول بالاسناد الذي قبله[،,]?\s*وهو ضعيف|"
    r"اسناده شديد الضعف|اسناد شديد الضعف|"
    r"اسناده تالف|اسناد تالف|حديث تالف|هذا الحديث له اسنادان[،,]?\s*وكلاهما ضعيف|"
    r"هذا الحديث له (?:ثلاثه|اربعه) اسانيد[،,]?\s*الاول:?\s*ضعيف|"
    r"حديث ضعيف|حديث غير محفوظ|ضعيف جدا|ضعيف الاسناد|ضعيف|"
    r"اسناده لين|اسناد لين|لين الاسناد|اسناده منقطع|اسناد منقطع|منقطع|"
    r"اسناده مرسل|حديث مرسل|مرسل|معضل|اسناده معضل|"
    r"اسناده مسلسل بالضعفاء|اسناده هالك|اسناد هالك|"
    r"منكر|حديث منكر|اسناده منكر|موضوع|حديث موضوع|باطل|حديث باطل|"
    r"شاذ|حديث شاذ|مضطرب|اسناده مضطرب|معلول|حديث معلول|حديث معل\b|معل\b|"
    r"لا يصح|لم يصح|اسناده واه|اسناد واه|واه|تالف|ساقط|متروك|"
    r"اثر ضعيف|اثر اسناده ضعيف|اثر في اسناده|هذا الاثر ضعيف|وهذا الاثر ضعيف|في اسناده|في سنده|"
    r"الصحيح وقفه|الصحيح ارساله|هذا اسناد ضعيف|هذا اسناد لا يصح|هذا اسناد اخطا فيه|هذا حديث ضعيف|وهو ضعيف|هو ضعيف)"
    r"(?:\b|$)"
)

CROSS_REF_PREV_ONLY_RE = re.compile(
    r"^(?:اسناده كسابقه|اسناد كسابقه|سنده كسابقه|اسناده كسابقيه|اسناده اسناد سابقه|"
    r"اسناده هو اسناد سابقه|"
    r"هو مكرر ما قبله|وهو مكرر ما قبله|الاسناد مكرر ما قبله|مكرر ما قبله|"
    r"هو مكرر سابقه|وهو مكرر سابقه|مكرر سابقه|هو مكرر الذي قبله|وهو مكرر الذي قبله|"
    r"هو مكرر\s*\(?[0-9]+\)?|وهو مكرر\s*\(?[0-9]+\)?|مكرر\s*\(?[0-9]+\)?|"
    r"انظر ما قبله|انظر الحديث السابق|انظر الحديث السالف|انظر التعليق السابق|"
    r"انظر سابقه|انظر تخريجه في الذي قبله|انظر تخريج الحديث السالف|"
    r"انظر الحديث الاتي|انظر تخريج الحديث رقم|انظر الحديث \([0-9]+\)|"
    r"كالذي قبله|كسابقه|حكمه كسابقه|"
    r"تقدم الكلام عليه|تقدم تخريجه|سلف الكلام عليه|سلف تخريجه|سلف تخريج هذه الطريق|"
    r"تقدم برقم|سلف برقم|مضي برقم|ياتي تخريجه برقم|سياتي برقم)"
)

# Extract an explicit same-book hadith number cross-reference (e.g. 'سلف تخريجه برقم (٩٨٨)', 'هو مكرر (٣٦١٤)')
CROSS_REF_NUM_RE = re.compile(
    r"(?:سلف(?:\s+تخريجه)?|تقدم(?:\s+تخريجه)?|مضي|ياتي(?:\s+تخريجه)?|سياتي|"
    r"(?:وهو\s+|هو\s+)?مكرر|"
    r"انظر(?:\s+تخريج)?(?:\s+الحديث(?:\s+الاتي)?(?:\s+عند\s+المصنف)?|\s+ما\s+سلف)?)"
    r"(?:\s+عند\s+المصنف)?\s*(?:برقم|رقم|\.)?\s*\(?\s*([0-9]{1,5})\s*\)?"
)

# Stop scanning for later authenticators when Shu'ayb moves on to OTHER hadiths in the chapter
OTHER_HADITH_SECTION_RE = re.compile(
    r"(?:\bوفي الباب\b|\bوفي هذا الباب\b|\bويعارضه\b|\bتنبيه\s*:)"
)

# Explicit upgrades of THIS hadith within the body of a weak-opening footnote
SELF_UPGRADE_SAHIH_RE = re.compile(
    r"(?<!لا )(?<!وليس )(?<!غير )(?:فهو صحيح لغيره|وهو صحيح لغيره|فقد صح هذا الحديث|"
    r"فالحديث صحيح بطرقه|فالحديث صحيح لغيره|والمتن صحيح|لكن المتن صحيح|لكن متن الحديث صحيح|"
    r"لكن الحديث صحيح|الا ان متنه صحيح|دون قوله[^\.]{1,95}فهو صحيح|شواهد تصح بها|"
    r"لكن الحديث صحيح من طريق|لكن الحديث دون قوله[^\.]{1,75}صحيح|والحديث صحيح بغير هذا السياق|"
    r"والحديث صحيح بشواهده|والحديث صحيح بطرقه|والحديث صحيح لغيره|وله شاهد صحيح|"
    r"صحيح لغيره|صحيح بشواهده|صحيح بطرقه)"
)
SELF_UPGRADE_HASAN_RE = re.compile(
    r"(?<!لا )(?<!وليس )(?<!غير )(?:فهو حسن لغيره|وهو حسن لغيره|فالحديث حسن لغيره|"
    r"والحديث حسن لغيره|والحديث حسن بشواهده|وله شاهد حسن|له شاهد حسن|"
    r"حسن لغيره|حسن بشواهده|له شواهد يتقوي بها|يتقوي بشواهده|يتقوي بها)"
)
NEGATED_UPGRADE_RE = re.compile(
    r"(?:لا يتقوي|لم يتقو|لا يصلح للشواهد|لا يرتقي|ليس له شاهد|لا شاهد له|"
    r"شاهد ضعيف|شواهد لا يفرح بها|لا يفرح به|وليس بصحيح|وليس بحسن)"
)

# Recognized scholars whose authentication/improvement of THIS hadith creates a genuine 'mukhtalaf'
AUTH_SCHOLAR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "الترمذي",
        re.compile(
            r"(?:صححه[^\.]{0,45}الترمذي|صحح له الترمذي|حسنه[^\.]{0,45}الترمذي|حسن الترمذي حديثه|"
            r"قال الترمذي[^\.]{0,80}(?:حديث حسن|حديث صحيح|حسن صحيح|حسن غريب|وهو حديث حسن|وهو حديث صحيح)|"
            r"وقال الترمذي[^\.]{0,80}(?:حديث حسن|حديث صحيح|حسن صحيح|حسن غريب|وهو حديث حسن|وهو حديث صحيح)|"
            r"الترمذي[^\.]{0,30}(?:حسن صحيح|حسن غريب|حديث حسن|حديث صحيح)|"
            r"الترمذي[^\.]{0,110}\.?\s*وقال\s*:\s*(?:هذا\s+)?(?:حديث [^\.]{0,35})?(?:حسن صحيح|حسن غريب|حديث حسن|حديث صحيح))"
        ),
    ),
    (
        "ابن حبان",
        re.compile(
            r"(?:صححه[^\.]{0,45}ابن حبان|وصححه ابن حبان|"
            r"(?:وهو في|اخرجه|رواه)[^\.]{0,75}صحيح ابن حبان|"
            r"(?:ذكره|عند|وهو عند) ابن حبان في\s*\"?صحيحه)"
        ),
    ),
    (
        "ابن خزيمة",
        re.compile(
            r"(?:صححه[^\.]{0,45}ابن خزيمه|وصححه ابن خزيمه|"
            r"(?:وهو في|اخرجه|رواه)[^\.]{0,75}صحيح ابن خزيمه|"
            r"(?:اخرجه|وهو عند|وابن خزيمه)[^\.]{0,95}ابن خزيمه\s*\([0-9٠-٩])"
        ),
    ),
    (
        "الحاكم",
        re.compile(
            r"(?:صححه[^\.]{0,45}الحاكم|وصححه الحاكم|"
            r"(?:قال|وقال) الحاكم[^\.]{0,55}(?:صحيح|علي شرط))"
        ),
    ),
    (
        "ابن حجر",
        re.compile(
            r"(?:(?:صححه|حسنه|قواه|جوده)[^\.]{0,35}(?:الحافظ|ابن حجر)|"
            r"(?:قال|وقال) (?:الحافظ|ابن حجر)[^\.]{0,45}(?:اسناده صحيح|اسناده حسن|حديث حسن|حديث صحيح|اسناده قوي|لا باس به))"
        ),
    ),
    (
        "البخاري",
        re.compile(r"(?:حسنه[^\.]{0,20}البخاري|صححه[^\.]{0,20}البخاري|جوده البخاري)"),
    ),
    (
        "النووي",
        re.compile(r"(?:(?:صححه|حسنه|جوده)[^\.]{0,30}النووي|قال النووي[^\.]{0,40}(?:صحيح|حسن))"),
    ),
    (
        "الذهبي",
        re.compile(r"(?:وافقه الذهبي|صححه الذهبي|حسنه الذهبي|جوده الذهبي|سكت عنه الذهبي)"),
    ),
    (
        "المنذري",
        re.compile(r"(?:(?:صححه|حسنه|جوده)[^\.]{0,30}المنذري|قال المنذري[^\.]{0,40}(?:صحيح|حسن|جيد))"),
    ),
    (
        "الحازمي",
        re.compile(r"(?:حسنه الحازمي|صححه الحازمي)"),
    ),
    (
        "ابن التركماني",
        re.compile(r"(?:صححه[^\.]{0,40}ابن التركماني|حسنه[^\.]{0,40}ابن التركماني)"),
    ),
    (
        "الضياء المقدسي",
        re.compile(r"(?:في المختاره|صححه الضياء)"),
    ),
    (
        "ابن القطان",
        re.compile(r"(?:صححه ابن القطان|حسنه ابن القطان)"),
    ),
    (
        "العراقي",
        re.compile(r"(?:صححه العراقي|حسنه العراقي|جوده العراقي)"),
    ),
    (
        "ابن كثير",
        re.compile(r"(?:صححه ابن كثير|حسنه ابن كثير|جوده ابن كثير)"),
    ),
    (
        "أحمد بن حنبل",
        re.compile(r"(?:صححه احمد|قواه احمد|قال احمد[^\.]{0,30}(?:صحيح|حسن|جيد))"),
    ),
    (
        "البوصيري",
        re.compile(
            r"(?:(?<!لم ي)(?<!لا ي)(?:صححه?|حسنه?|جوده?|قواه?)[^\.]{0,45}البوصيري|"
            r"البوصيري[^\.]{0,65}(?:هذا اسناد صحيح|اسناد صحيح|اسناده صحيح|هذا اسناد حسن|"
            r"اسناد حسن|اسناده حسن|رجاله ثقات|رجاله كلهم ثقات|"
            r"فحسن (?:اسناده|الاسناد|الحديث)|فصحح (?:اسناده|الاسناد|الحديث)))"
        ),
    ),
    (
        "الهيثمي",
        re.compile(
            r"(?:(?:صححه|حسنه|جوده)[^\.]{0,30}الهيثمي|"
            r"قال الهيثمي[^\.]{0,45}(?:رجاله رجال الصحيح|رجاله ثقات|اسناده حسن|اسناده جيد|اسناده صحيح))"
        ),
    ),
    (
        "الألباني",
        re.compile(
            r"(?:الالباني[^\.]{0,55}(?:صححه|حسنه|صحيحته|صحيح ابن ماجه|صحيح ابي داود|صحيح الجامع)|"
            r"(?:صححه|حسنه)[^\.]{0,30}الالباني)"
        ),
    ),
    (
        "السيوطي",
        re.compile(r"(?:(?:صححه|حسنه)[^\.]{0,25}السيوطي)"),
    ),
    (
        "ابن عبد الهادي",
        re.compile(r"(?:(?:صححه|حسنه)[^\.]{0,30}(?:ابن عبد الهادي|صاحب \"?التنقيح))"),
    ),
    (
        "ابن القيم",
        re.compile(r"(?:(?:صححه|حسنه|جوده)[^\.]{0,30}ابن القيم)"),
    ),
)

# Generic fallback for "صححه فلان / حسنه فلان" if scholar wasn't in the list above
GENERIC_AUTH_VERB_RE = re.compile(
    r"(?<!لم ي)(?<!لا ي)\b(?:صححه|وصححه|حسنه|وحسنه|جوده|وجوده)\s+([^\.،؛\n]{2,35})"
)

# Recognized weakeners extracted from footnote (capped to MAX_WEAKENERS = 3)
WEAKENER_SCHOLAR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("أبو داود", re.compile(r"(?:ضعفه ابو داود|اعله ابو داود|انكره ابو داود)")),
    ("ابن ماجه", re.compile(r"(?:ضعفه ابن ماجه|اعله ابن ماجه|قال ابن ماجه[^\.]{0,35}(?:ليس له اصل|وهم|خطا))")),
    ("البخاري", re.compile(r"(?:ضعفه[^\.]{0,45}البخاري|اعله[^\.]{0,45}البخاري|قال البخاري[^\.]{0,40}(?:منكر|مرسل|لا يصح|ضعيف|وهم|خطا))")),
    ("أحمد بن حنبل", re.compile(r"(?:ضعفه[^\.]{0,45}احمد|انكره[^\.]{0,45}احمد|استنكره[^\.]{0,45}احمد|قال احمد[^\.]{0,40}(?:منكر|ضعيف|لا يصح|ليس بشيء|كذاب))")),
    ("الدارقطني", re.compile(r"(?:ضعفه[^\.]{0,45}الدارقطني|اعله[^\.]{0,45}الدارقطني|قال الدارقطني[^\.]{0,40}(?:مرسل|ضعيف|منكر|وهم|لا يصح|موقوف|كذاب|متروك))")),
    ("أبو حاتم", re.compile(r"(?:ضعفه[^\.]{0,45}ابو حاتم|اعله[^\.]{0,45}ابو حاتم|قال ابو حاتم[^\.]{0,40}(?:منكر|ضعيف|مرسل|باطل|لا يصح|وهم|متروك|كذاب))")),
    ("النسائي", re.compile(r"(?:ضعفه[^\.]{0,45}النسايي|قال النسايي[^\.]{0,40}(?:منكر|غير محفوظ|ضعيف|مرسل|خطا|متروك|ليس بثقه))")),
    ("البيهقي", re.compile(r"(?:ضعفه[^\.]{0,45}البيهقي|قال البيهقي[^\.]{0,40}(?:ضعيف|مرسل|منقطع|منكر|لا يصح))")),
    ("ابن حجر", re.compile(r"(?:ضعفه[^\.]{0,35}(?:الحافظ|ابن حجر)|قال (?:الحافظ|ابن حجر)[^\.]{0,40}(?:ضعيف|مرسل|منقطع|معلول|متروك))")),
    ("ابن معين", re.compile(r"(?:ضعفه[^\.]{0,35}ابن معين|قال ابن معين[^\.]{0,40}(?:ضعيف|ليس بشيء|لا يصح|كذاب))")),
    ("ابن المديني", re.compile(r"(?:ضعفه[^\.]{0,35}ابن المديني|اعله[^\.]{0,35}ابن المديني|قال ابن المديني[^\.]{0,40}(?:ضعيف|يضع|منكر))")),
    ("مسلم", re.compile(r"(?:ضعفه[^\.]{0,35}مسلم\b|اعله[^\.]{0,35}مسلم\b)")),
    ("ابن أبي حاتم", re.compile(r"(?:قال ابن ابي حاتم[^\.]{0,40}(?:مرسل|ضعيف|منكر|معلول))")),
    ("الذهبي", re.compile(r"(?:ضعفه[^\.]{0,35}الذهبي|انكره[^\.]{0,35}الذهبي|قال الذهبي[^\.]{0,40}(?:منكر|ضعيف|موضوع|باطل))")),
    ("البوصيري", re.compile(r"(?:ضعفه[^\.]{0,35}البوصيري|قال البوصيري[^\.]{0,45}(?:ضعيف|مجهول|متروك|منقطع|مرسل|واه|موضوع))")),
    ("ابن الجوزي", re.compile(r"(?:ابن الجوزي في \"?الموضوعات|حكم عليه ابن الجوزي بالوضع)")),
)

COMPILER_WEAK_REMARK_RE = re.compile(
    r"(?:هذا حديث منكر|حديث منكر|وليس بالقوي|ليس بالقوي|وهو ضعيف|حديث ضعيف|"
    r"ليس بصحيح|لا يصح|باطل|هذا الحديث وهم|هذا وهم|والثاني وهم|ليس له اصل|وهو مرسل|مرسل|"
    r"لم يسمع|ليس بمتصل|منقطع|اخطا فيه|هذا خطا|انكر هذا الحديث)"
)


@dataclass(slots=True)
class ArnautVerdict:
    """Structured grading output from a Shu'ayb al-Arna'ut Risalah footnote."""

    grade_tier: GradeTier
    grade_authenticated_by: str = ""
    grade_weakened_list: list[str] = field(default_factory=list)
    grade_note_ar: str = ""
    drop_reason: str = ""
    is_mawquf_hint: bool = False
    is_maqtu_hint: bool = False
    is_mursal_hint: bool = False
    needs_prev_inherit: bool = False
    verdict_footnote_raw: str = ""


def _norm_ar_fast(text: str) -> str:
    s = strip_diacritics(text).translate(ARABIC_CHAR_MAP)
    for pat, repl in VERDICT_OCR_FIXES:
        s = pat.sub(repl, s)
    return re.sub(r"\s+", " ", s).strip()


def split_risalah_page(raw_text: str) -> tuple[str, str]:
    """Split a Dar al-Risalah turath.io page into (body, footnote_raw).

    Priority:
      1. Underscore separator line ('_________').
      2. Last '<hr>' whose right side is actual footnote prose (not a heading/hadith).
      3. Strips printed dot-filler lines ('. . . . .') from body.
    """
    if not raw_text:
        return "", ""
    text = html.unescape(raw_text)
    m_under = UNDERSCORE_SEP_RE.search(text)
    if m_under:
        body = text[: m_under.start()]
        fn = text[m_under.end() :]
    else:
        hrs = list(HR_TAG_RE.finditer(text))
        body, fn = text, ""
        if hrs:
            last_hr = hrs[-1]
            after = text[last_hr.end() :].strip()
            # Ensure right side is footnote prose (not a <span data-type="title"> or numbered hadith)
            if after and not re.match(r"^<span\b", after, re.IGNORECASE) and not re.match(
                r"^[٠-٩0-9]{1,5}\s*[-–—]\s*(?:حد|أخب)", after
            ):
                body = HR_TAG_RE.sub("\n", text[: last_hr.start()])
                fn = after
            else:
                body = HR_TAG_RE.sub("\n", text)
    body = DOT_FILLER_LINE_RE.sub("", body).strip()
    return body, fn.strip()


def is_risalah_cover_page(
    vol: str | None,
    page_num: int | None,
    body: str,
    book_short_title_norm: str = "",
) -> bool:
    """Detect intro / per-volume cover & copyright pages inside Dar al-Risalah books."""
    if vol and "مقدم" in vol:
        return True
    if page_num is None or page_num > 4:
        return False
    b_no_span = TITLE_SPAN_TAG_RE.sub("", body)
    bn = normalize_ar(b_no_span)
    if not bn:
        return True
    if any(
        k in bn
        for k in (
            "حقوق الطبع محفوظه",
            "جميع الحقوق محفوظه",
            "دار الرساله العالميه",
            "يمنع طبع هذا الكتاب",
            "طبعه خاصه",
        )
    ):
        return True
    if "تصنيف" in bn and ("حققه" in bn or "الامام" in bn or "الحافظ" in bn):
        return True
    if bn == "بسم الله الرحمن الرحيم":
        return True
    if book_short_title_norm and re.match(
        rf"^{re.escape(book_short_title_norm)}\s*\(?[0-9]*\)?$", bn
    ):
        return True
    return False


def _strip_continuation_eq(text: str) -> str:
    """Clean leading/trailing '=' continuation markers and any stray diacritics around them."""
    s = re.sub(r"^[\s\u064B-\u065F\u0670=]+", "", text)
    s = re.sub(r"[\s\u064B-\u065F\u0670=]+$", "", s)
    return s.strip()


def stitch_risalah_footnotes(
    pages_footnotes: Iterable[tuple[int, str]],
    *,
    marker_style: MarkerStyle = "caret",
) -> dict[tuple[int, int], str]:
    """Stitch multi-page Dar al-Risalah footnotes into {(page_idx_1based, marker_num): text}.

    Continuations across pages (starting with '=' or having no leading marker) are appended
    seamlessly onto the most recently opened footnote from the preceding page.
    """
    marker_re = FN_CARET_START_RE if marker_style == "caret" else FN_PAREN_START_RE
    fn_map: dict[tuple[int, int], str] = {}
    last_key: tuple[int, int] | None = None

    for page_idx, fn_raw in pages_footnotes:
        fn_s = fn_raw.strip()
        if not fn_s:
            continue
        matches = list(marker_re.finditer(fn_s))
        if not matches:
            cont = _strip_continuation_eq(fn_s)
            if cont and last_key is not None:
                fn_map[last_key] = f"{fn_map[last_key]}\n{cont}"
            continue

        prefix = fn_s[: matches[0].start()].strip()
        if prefix and last_key is not None:
            cont = _strip_continuation_eq(prefix)
            if cont:
                fn_map[last_key] = f"{fn_map[last_key]}\n{cont}"

        for i, m in enumerate(matches):
            raw_num = next(g for g in m.groups() if g is not None)
            m_num = int(raw_num.translate(ARABIC_CHAR_MAP))
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(fn_s)
            chunk = _strip_continuation_eq(fn_s[start:end])
            key = (page_idx, m_num)
            if key in fn_map:
                fn_map[key] = f"{fn_map[key]}\n{chunk}"
            else:
                fn_map[key] = chunk
            last_key = key

    return fn_map


def _quran_spans(text: str) -> list[tuple[int, int]]:
    if "﴿" not in text:
        return []
    return [(m.start(), m.end()) for m in QURAN_BLOCK_RE.finditer(text)]


def _in_spans(pos: int, spans: list[tuple[int, int]]) -> bool:
    for s, e in spans:
        if s <= pos < e:
            return True
    return False


def extract_page_markers_from_text(
    text: str,
    page_idx: int,
    fn_map: dict[tuple[int, int], str],
    *,
    marker_style: MarkerStyle = "caret",
) -> list[tuple[int, int]]:
    """Return ordered list of (page_idx, marker_num) keys referenced in a hadith fragment.

    Protects Quranic verse numbers inside ﴿...﴾ from ever being treated as paren footnote markers.
    """
    refs: list[tuple[int, int]] = []
    q_spans = _quran_spans(text)
    if marker_style == "caret":
        for m in BODY_CARET_MARKER_RE.finditer(text):
            n = int(m.group(1).translate(ARABIC_CHAR_MAP))
            key = (page_idx, n)
            if key in fn_map and key not in refs:
                refs.append(key)
        # Fallback for the rare typo pages (e.g. p391, p437, p1803) where '^' was dropped in body
        if not refs:
            for m in BODY_TYPO_PAREN_MARKER_RE.finditer(text):
                if _in_spans(m.start(), q_spans):
                    continue
                n = int(m.group(1).translate(ARABIC_CHAR_MAP))
                key = (page_idx, n)
                if key in fn_map and key not in refs:
                    refs.append(key)
    else:
        for m in BODY_TYPO_PAREN_MARKER_RE.finditer(text):
            if _in_spans(m.start(), q_spans):
                continue
            n = int(m.group(1).translate(ARABIC_CHAR_MAP))
            key = (page_idx, n)
            if key in fn_map and key not in refs:
                refs.append(key)
    return refs


def strip_body_footnote_markers(
    text: str,
    *,
    strip_typo_parens: bool = False,
    paren_marker_nums: set[int] | None = None,
) -> str:
    """Remove inline superscript markers like (^١) or matched paren markers (١) cleanly.

    Never strips parenthesized verse numbers inside Quranic ﴿...﴾ blocks!
    """
    out = re.sub(r"\s*\(\^[٠-٩0-9]{1,2}\)", "", text)
    if paren_marker_nums:
        q_spans = _quran_spans(out)

        def _repl_paren(m: re.Match[str]) -> str:
            if _in_spans(m.start(), q_spans):
                return m.group(0)
            n = int(m.group(2).translate(ARABIC_CHAR_MAP))
            if n not in paren_marker_nums:
                return m.group(0)
            lead_sp, trail_sp = m.group(1), m.group(3)
            # Check char right after match to avoid double space or glued words
            after_char = out[m.end() : m.end() + 1]
            before_char = out[m.start() - 1 : m.start()] if m.start() > 0 else ""
            if after_char and after_char in ".,،؛:!؟»\"])}\n":
                return ""
            if before_char and not before_char.isspace() and after_char and not after_char.isspace():
                return " " if (lead_sp or trail_sp) else ""
            return " " if (lead_sp and trail_sp) else (lead_sp or trail_sp)

        out = re.sub(r"([ \t]*)\(([٠-٩0-9]{1,2})\)([ \t]*)", _repl_paren, out)
    elif strip_typo_parens:
        out = re.sub(r"\s*\([١٢٣٤٥12345]\)(?=\s*[\.\،؛:!؟»\"]?\s*(?:$|\n))", "", out)
    return out


def extract_cross_ref_hadith_num(fn_text: str) -> int | None:
    """Extract an explicit same-book target hadith number from cross-ref footnotes like 'سلف تخريجه برقم (٩٨٨)'."""
    if not fn_text:
        return None
    head = _norm_ar_fast(fn_text[:180])
    # Exclude citations into OTHER books ('في المسند (21868)', 'أخرجه البخاري (123)')
    first_sent = re.split(r"(?:(?<!\.)\.(?!\.)|\n)", head)[0].strip()
    if re.search(r"(?:المسند|احمد|البخاري|مسلم|ابو داود|ابي داود|ابن ماجه|النسايي|العلل|المغني)", first_sent):
        return None
    m = CROSS_REF_NUM_RE.search(first_sent)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _score_verdict_candidate(fn_text: str) -> int:
    """Rank how likely a footnote block is the primary hadith grading footnote."""
    if not fn_text:
        return -100
    first_line = fn_text.splitlines()[0].strip()
    n1 = _norm_ar_fast(first_line)
    first_sent = re.split(r"(?:(?<!\.)\.(?!\.)|\n)", _norm_ar_fast(fn_text[:300]))[0].strip()
    if VERDICT_OPEN_SIGNAL_RE.match(first_sent):
        # Direct explicit grading verdict at start -> highest score
        if SAHIH_OPEN_RE.match(first_sent) or HASAN_OPEN_RE.match(first_sent) or WEAK_OPEN_RE.match(first_sent) or RIJAL_THIQAT_OPEN_RE.match(first_sent):
            return 100
        return 75
    # Check if an explicit grading verdict appears right after a short lead-in like
    # "قوله: «سدوا الخلل» صحيح لغيره" or "تسليمه ﷺ تسليمة واحدة صحيح، وهذا إسناد ضعيف"
    head = _norm_ar_fast(fn_text[:280])
    if re.search(
        r"\b(?:اسناده صحيح|واسناده صحيح|حديث صحيح|حديث قوي|صحيح لغيره|اسناده حسن|واسناده حسن|"
        r"حديث حسن|حسن لغيره|اسناده ضعيف|واسناده ضعيف|رجاله ثقات|اسناده قوي|اسناده قابل للتحسين|"
        r"باسناد صحيح|بسند صحيح|صحيح مرفوعا|صحيح، وهذا اسناد ضعيف|ضعيفان|ضعيف يعتبر به)\b",
        head,
    ):
        return 60
    # Direct attribution to Sahih al-Bukhari or Sahih Muslim (excluding al-Tarikh / al-Tamyiz!)
    if re.search(
        r"(?:هو في\s*\"?صحيح (?:البخاري|مسلم)|(?:اخرجه|اخرج|رواه)[^\.]{0,75}\b(?:البخاري(?!\s+في\s+\"?(?:التاريخ|الضعفاء|الادب|خلق))|مسلم(?!\s+في\s+\"?التمييز)))",
        first_sent,
    ):
        return 50
    if EDITORIAL_FN_OPEN_RE.match(n1):
        # Pure editorial/manuscript/lexical note -> lowest priority
        return -10
    return 5


def _extract_first_verdict_sentence(fn_text: str, max_len: int = 240) -> str:
    """Extract a clean, human-readable Arabic verdict summary from the opening of a footnote."""
    cleaned = clean_raw_markup(fn_text, preserve_newlines=True)
    if not cleaned:
        return ""
    first_para = cleaned.splitlines()[0].strip()
    # Split at the first period followed by space/end (preserving abbreviations/numbers)
    m = re.search(r"\.(?:\s|$)", first_para)
    sent = first_para[: m.end()].strip() if m else first_para
    if len(sent) > max_len:
        sent = sent[: max_len - 1].rstrip() + "…"
    return sent


def _extract_authenticators(scope_norm: str) -> list[str]:
    """Find recognized scholars who authenticated/improved THIS hadith within this_hadith_scope."""
    found: list[str] = []
    for name, pat in AUTH_SCHOLAR_PATTERNS:
        m = pat.search(scope_norm)
        if not m:
            continue
        ctx_start = max(0, m.start() - 55)
        ctx_end = min(len(scope_norm), m.end() + 55)
        ctx = scope_norm[ctx_start:ctx_end]
        # Guard against "وقع في المطبوع من صحيح ابن خزيمة خطأ", "ابن خزيمة في التوحيد",
        # or opposing-wording citations ("وخالفه من هو أوثق منه فقد رواه... عند ابن خزيمة")!
        if name in {"ابن خزيمة", "ابن حبان"}:
            if re.search(r"(?:تحرف|خطا|في المطبوع من|في \"?التوحيد|في \"?المجروحين)", ctx) and "صححه" not in ctx:
                continue
            if re.search(r"(?:وخالفه|فقد رواه|بغير هذا اللفظ)", scope_norm[max(0, m.start() - 90) : m.start()]):
                continue
        if name == "الترمذي" and re.search(r"(?:ليس بصحيح|غير صحيح|معلول)", m.group(0)):
            continue
        if name not in found:
            found.append(name)
    if not found:
        for gm in GENERIC_AUTH_VERB_RE.finditer(scope_norm):
            who = gm.group(1).strip(" ،؛:.")
            # Skip prepositions, adverbs, non-scholar words, and negated phrases
            if (
                who
                and len(who) >= 3
                and "!" not in who
                and not re.search(r"[0-9٠-٩]", who)
                and not re.match(
                    r"^(?:له|بها|به|علي|في|من|ان|الا|هذا|ذلك|كذلك|بمجموع|بمتابعات|بشواهده|بطرقه|"
                    r"بغير|مرفوعا|موقوفا|الحديث|الحكم|الثاني|الاول|لا |لم |ما |و?ضعفه|بالارقام|برقم|"
                    r"والحسنه|الحسنه|فان|وقد|ايضا|هنا|هناك|عنه|فيما|لانه|بهذا|عليها)\b",
                    who,
                )
            ):
                who = re.sub(r"\s+في\s+.*$", "", who).strip()
                short_who = " ".join(who.split()[:3])
                if short_who and short_who not in found:
                    found.append(short_who)
    return found


def _extract_weakeners(
    scope_norm: str,
    *,
    compiler_name: str = "",
    compiler_weakened: bool = False,
    max_items: int = 3,
) -> list[str]:
    """Extract up to MAX_WEAKENERS (3) key scholars who weakened the hadith."""
    weakeners: list[str] = ["شعيب الأرنؤوط"]
    if compiler_weakened and compiler_name and compiler_name not in weakeners:
        weakeners.append(compiler_name)
    for name, pat in WEAKENER_SCHOLAR_PATTERNS:
        if len(weakeners) >= max_items:
            break
        if name in weakeners:
            continue
        if pat.search(scope_norm):
            weakeners.append(name)
    return weakeners[:max_items]


def classify_arnaut_verdict(
    fn_texts: list[str],
    *,
    compiler_name: str = "أبو داود",
    compiler_remark: str = "",
    prev_verdict: ArnautVerdict | None = None,
    defer_numbered_cross_ref: bool = False,
) -> ArnautVerdict:
    """Select the grading footnote and classify Shu'ayb al-Arna'ut's verdict with scholarly rigor."""
    compiler_norm = _norm_ar_fast(compiler_remark) if compiler_remark else ""
    compiler_weakened = bool(compiler_norm and COMPILER_WEAK_REMARK_RE.search(compiler_norm))

    if not fn_texts:
        return ArnautVerdict(
            grade_tier="unknown",
            grade_note_ar=f"تعليق {compiler_name}: {compiler_remark[:180]}" if compiler_remark else "",
        )

    # Pick best verdict candidate (on tie, prefer later footnote — verdicts usually sit at end of hadith)
    scored = [(_score_verdict_candidate(t), idx, t) for idx, t in enumerate(fn_texts)]
    best_score, _, chosen = max(scored, key=lambda x: (x[0], x[1]))

    if best_score < 0:
        # All attached footnotes are purely editorial/lexical (no grading verdict on this hadith)
        note = f"تعليق {compiler_name}: {compiler_remark[:180]}" if compiler_remark else ""
        return ArnautVerdict(
            grade_tier="unknown",
            grade_note_ar=note,
            verdict_footnote_raw=chosen[:400],
        )

    full_norm = _norm_ar_fast(chosen.replace("\n", " "))
    # Split on single sentence-ending periods (ignoring ellipsis '...')
    first_sent_norm = re.split(r"(?:(?<!\.)\.(?!\.)|\n)", _norm_ar_fast(chosen[:360]))[0].strip()
    first_two_norm = " ".join(re.split(r"(?:(?<!\.)\.(?!\.)|\n)", _norm_ar_fast(chosen[:500]))[:2]).strip()

    # Truncate before "وفي الباب" so gradings of OTHER Sahabis' hadiths never leak into this hadith
    m_other = OTHER_HADITH_SECTION_RE.search(full_norm)
    this_scope_norm = full_norm[: m_other.start()] if m_other else full_norm

    verdict_summary = _extract_first_verdict_sentence(chosen)
    if compiler_remark:
        short_comp = clean_raw_markup(compiler_remark, preserve_newlines=False)[:140]
        verdict_summary = f"{verdict_summary} | {short_comp}" if verdict_summary else short_comp

    # Narration type hints from Arna'ut's opening sentence
    is_mawquf = bool(
        re.search(
            r"(?:موقوفا?\b|اثر اسناده|اثر صحيح|اثر حسن|اثر ضعيف|الاثر صحيح|"
            r"الصحيح وقفه|الوقف اصح|الموقوف اصح|وهو موقوف)",
            first_sent_norm,
        )
        and not re.search(r"(?:المرفوع منه|المرفوع هو الراجح|ورفعه هو الراجح)", first_sent_norm)
    )
    is_maqtu = bool(re.search(r"\b(?:مقطوعا?|قول التابعي)\b", first_sent_norm))
    is_mursal = bool(
        re.search(r"(?:\bمرسل\b|الصحيح ارساله|لكنه مرسل|وهو مرسل|اسناده مرسل)", first_sent_norm)
    )

    # Priority A: Pure cross-reference to preceding hadith ('إسناده كسابقه' / 'انظر ما قبله' / 'هو مكرر (N)')
    if CROSS_REF_PREV_ONLY_RE.match(first_sent_norm) and not (
        SAHIH_OPEN_RE.match(first_sent_norm)
        or HASAN_OPEN_RE.match(first_sent_norm)
        or WEAK_OPEN_RE.match(first_sent_norm)
        or RIJAL_THIQAT_OPEN_RE.match(first_sent_norm)
    ):
        has_explicit_num_ref = defer_numbered_cross_ref and (
            extract_cross_ref_hadith_num(chosen) is not None
        )
        if not has_explicit_num_ref and prev_verdict is not None and prev_verdict.grade_tier != "unknown":
            return ArnautVerdict(
                grade_tier=prev_verdict.grade_tier,
                grade_authenticated_by=prev_verdict.grade_authenticated_by,
                grade_weakened_list=list(prev_verdict.grade_weakened_list),
                grade_note_ar=verdict_summary,
                drop_reason=prev_verdict.drop_reason,
                is_mawquf_hint=is_mawquf or prev_verdict.is_mawquf_hint,
                is_maqtu_hint=is_maqtu or prev_verdict.is_maqtu_hint,
                is_mursal_hint=is_mursal or prev_verdict.is_mursal_hint,
                needs_prev_inherit=True,
                verdict_footnote_raw=chosen[:400],
            )
        return ArnautVerdict(
            grade_tier="unknown",
            grade_note_ar=verdict_summary,
            is_mawquf_hint=is_mawquf,
            is_maqtu_hint=is_maqtu,
            is_mursal_hint=is_mursal,
            needs_prev_inherit=True,
            verdict_footnote_raw=chosen[:400],
        )

    # Priority B: Explicit Sahih opening (takes precedence over trailing 'وهذا إسناد ضعيف')
    if SAHIH_OPEN_RE.match(first_sent_norm) and not SAHIH_OPEN_EXCLUDE_RE.match(first_sent_norm):
        is_explicit_hadith_sahih = bool(
            re.match(r"^(?:حديث صحيح|حديث قوي|صحيح لغيره|صحيح بطرقه|صحيح بشواهده|صحيح دون|صحيح\b)", first_sent_norm)
        )
        if not is_explicit_hadith_sahih and SAHIH_MATN_INVALIDATED_RE.search(first_sent_norm):
            auths = _extract_authenticators(this_scope_norm)
            weaks = _extract_weakeners(
                this_scope_norm, compiler_name=compiler_name, compiler_weakened=compiler_weakened
            )
            if auths:
                return ArnautVerdict(
                    grade_tier="mukhtalaf",
                    grade_authenticated_by="، ".join(auths[:4]),
                    grade_weakened_list=weaks,
                    grade_note_ar=verdict_summary,
                    is_mawquf_hint=is_mawquf,
                    is_maqtu_hint=is_maqtu,
                    is_mursal_hint=is_mursal,
                    verdict_footnote_raw=chosen[:400],
                )
            return ArnautVerdict(
                grade_tier="daif_consensus",
                grade_weakened_list=weaks,
                grade_note_ar=verdict_summary,
                drop_reason="explicit_weak:matn_invalidated",
                is_mawquf_hint=is_mawquf,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=is_mursal,
                verdict_footnote_raw=chosen[:400],
            )
        return ArnautVerdict(
            grade_tier="sahih",
            grade_authenticated_by="شعيب الأرنؤوط",
            grade_weakened_list=[compiler_name] if compiler_weakened else [],
            grade_note_ar=verdict_summary,
            is_mawquf_hint=is_mawquf,
            is_maqtu_hint=is_maqtu,
            is_mursal_hint=is_mursal,
            verdict_footnote_raw=chosen[:400],
        )

    # Priority C: Explicit Hasan opening (takes precedence over trailing 'وهذا إسناد ضعيف')
    if HASAN_OPEN_RE.match(first_sent_norm):
        return ArnautVerdict(
            grade_tier="hasan",
            grade_authenticated_by="شعيب الأرنؤوط",
            grade_weakened_list=[compiler_name] if compiler_weakened else [],
            grade_note_ar=verdict_summary,
            is_mawquf_hint=is_mawquf,
            is_maqtu_hint=is_maqtu,
            is_mursal_hint=is_mursal,
            verdict_footnote_raw=chosen[:400],
        )

    # Priority D: 'رجاله ثقات' / 'رجال إسناده ثقات' / 'رجاله لا بأس بهم'
    if RIJAL_THIQAT_OPEN_RE.match(first_sent_norm):
        is_la_bas = first_sent_norm.startswith("رجاله لا باس بهم")
        base_tier: GradeTier = "hasan" if is_la_bas else "sahih"
        has_defect = bool(RIJAL_DEFECT_RE.search(first_two_norm))
        is_resolved = bool(RIJAL_RESOLVED_RE.search(first_two_norm))
        if not has_defect or is_resolved:
            return ArnautVerdict(
                grade_tier=base_tier,
                grade_authenticated_by="شعيب الأرنؤوط",
                grade_weakened_list=[compiler_name] if compiler_weakened else [],
                grade_note_ar=verdict_summary,
                is_mawquf_hint=is_mawquf,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=is_mursal,
                verdict_footnote_raw=chosen[:400],
            )
        # Check if upgraded by Arna'ut himself or authenticated by another scholar
        if not NEGATED_UPGRADE_RE.search(this_scope_norm):
            if SELF_UPGRADE_SAHIH_RE.search(this_scope_norm):
                return ArnautVerdict(
                    grade_tier="sahih",
                    grade_authenticated_by="شعيب الأرنؤوط",
                    grade_note_ar=verdict_summary,
                    is_mawquf_hint=is_mawquf,
                    is_maqtu_hint=is_maqtu,
                    is_mursal_hint=is_mursal,
                    verdict_footnote_raw=chosen[:400],
                )
            if SELF_UPGRADE_HASAN_RE.search(this_scope_norm):
                return ArnautVerdict(
                    grade_tier="hasan",
                    grade_authenticated_by="شعيب الأرنؤوط",
                    grade_note_ar=verdict_summary,
                    is_mawquf_hint=is_mawquf,
                    is_maqtu_hint=is_maqtu,
                    is_mursal_hint=is_mursal,
                    verdict_footnote_raw=chosen[:400],
                )
        auths = _extract_authenticators(this_scope_norm)
        weaks = _extract_weakeners(
            this_scope_norm, compiler_name=compiler_name, compiler_weakened=compiler_weakened
        )
        if auths:
            return ArnautVerdict(
                grade_tier="mukhtalaf",
                grade_authenticated_by="، ".join(auths[:4]),
                grade_weakened_list=weaks,
                grade_note_ar=verdict_summary,
                is_mawquf_hint=is_mawquf,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=is_mursal,
                verdict_footnote_raw=chosen[:400],
            )
        # Authentic Mawquf where Arna'ut explicitly says 'رجاله ثقات، والموقوف أصح' -> keep as sahih/hasan mawquf!
        if is_mawquf and not re.search(r"(?:مرسل|منقطع|انقطاع|مدلس|معلول|شاذ|منكر|ضعيف)", first_sent_norm):
            return ArnautVerdict(
                grade_tier=base_tier,
                grade_authenticated_by="شعيب الأرنؤوط",
                grade_note_ar=verdict_summary,
                is_mawquf_hint=True,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=False,
                verdict_footnote_raw=chosen[:400],
            )
        m_def = RIJAL_DEFECT_RE.search(first_two_norm)
        reason_tag = m_def.group(0).strip() if m_def else "illa"
        return ArnautVerdict(
            grade_tier="daif_consensus",
            grade_weakened_list=weaks,
            grade_note_ar=verdict_summary,
            drop_reason=f"rijal_thiqat_illa:{reason_tag}",
            is_mawquf_hint=is_mawquf,
            is_maqtu_hint=is_maqtu,
            is_mursal_hint=is_mursal,
            verdict_footnote_raw=chosen[:400],
        )

    # Priority E: Explicit Weak / Mursal / Munkar / Mawdu' / Munqati' opening
    if WEAK_OPEN_RE.match(first_sent_norm):
        # 1) Check if Arna'ut himself upgrades THIS hadith (or a major clause of it) in the footnote
        if not NEGATED_UPGRADE_RE.search(this_scope_norm):
            if SELF_UPGRADE_SAHIH_RE.search(this_scope_norm):
                return ArnautVerdict(
                    grade_tier="sahih",
                    grade_authenticated_by="شعيب الأرنؤوط",
                    grade_note_ar=verdict_summary,
                    is_mawquf_hint=is_mawquf,
                    is_maqtu_hint=is_maqtu,
                    is_mursal_hint=is_mursal,
                    verdict_footnote_raw=chosen[:400],
                )
            if SELF_UPGRADE_HASAN_RE.search(this_scope_norm):
                return ArnautVerdict(
                    grade_tier="hasan",
                    grade_authenticated_by="شعيب الأرنؤوط",
                    grade_note_ar=verdict_summary,
                    is_mawquf_hint=is_mawquf,
                    is_maqtu_hint=is_maqtu,
                    is_mursal_hint=is_mursal,
                    verdict_footnote_raw=chosen[:400],
                )

        # 2) Check if another recognized scholar authenticated/improved THIS hadith -> mukhtalaf
        auths = _extract_authenticators(this_scope_norm)
        weaks = _extract_weakeners(
            this_scope_norm, compiler_name=compiler_name, compiler_weakened=compiler_weakened
        )
        if auths:
            return ArnautVerdict(
                grade_tier="mukhtalaf",
                grade_authenticated_by="، ".join(auths[:4]),
                grade_weakened_list=weaks,
                grade_note_ar=verdict_summary,
                is_mawquf_hint=is_mawquf,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=is_mursal,
                verdict_footnote_raw=chosen[:400],
            )

        # 3) Zero authenticating signals anywhere in this hadith's footnote -> quarantine
        m_wk = WEAK_OPEN_RE.match(first_sent_norm)
        reason_tag = m_wk.group(0).strip() if m_wk else "weak"
        return ArnautVerdict(
            grade_tier="daif_consensus",
            grade_weakened_list=weaks,
            grade_note_ar=verdict_summary,
            drop_reason=f"explicit_weak:{reason_tag}",
            is_mawquf_hint=is_mawquf,
            is_maqtu_hint=is_maqtu,
            is_mursal_hint=is_mursal,
            verdict_footnote_raw=chosen[:400],
        )

    # Priority F: Body-level verdict fallback for unusual openings
    # (e.g. 'قوله: "..." صحيح لغيره، وهذا إسناد ضعيف' or 'هذا الحديث من رواية ابن داسة وحده. وإسناده صحيح'
    #  or 'تسليمه ﷺ تسليمة واحدة صحيح، وهذا إسناد ضعيف' or 'هذا الحديث له إسنادان: الأول صحيح...')
    if re.search(
        r"(?:\b(?:اسناده صحيح|واسناده صحيح|وهو اسناد صحيح|اسناد صحيح علي شرط|حديث صحيح|حديث قوي|صحيح لغيره|"
        r"اسناده قوي|اسناده جيد|باسناد صحيح|بسند صحيح|صحيح مرفوعا|صحيح بطرقه|منه صحيح[،,]|"
        r"صحيح، وهذا اسناد ضعيف|صحيح وهذا اسناد ضعيف|صحيح[،,]?\s+(?:دون قوله|وهذا اسناد|من حديث)|"
        r"وقد سلف الحديث باسناد صحيح|وهو صحيح علي شرط|واسناده اليه صحيح)\b|صحيحه[،,]?\s+وهذا اسناد ضعيف)",
        first_two_norm,
    ):
        return ArnautVerdict(
            grade_tier="sahih",
            grade_authenticated_by="شعيب الأرنؤوط",
            grade_note_ar=verdict_summary,
            is_mawquf_hint=is_mawquf,
            is_maqtu_hint=is_maqtu,
            is_mursal_hint=is_mursal,
            verdict_footnote_raw=chosen[:400],
        )
    # Multi-isnad opening ('هذا الحديث له إسنادان' / 'في الحديث إسنادان' / 'للحديث ثلاثة أسانيد')
    if re.search(
        r"^(?:هذا الحديث|هذا حديث|للحديث|في الحديث|حديثان)\s+(?:(?:له|لهما|فيه|رواه)\s+)?[^\.]{0,35}(?:اسنادان|اسانيد|باسنادين)",
        first_sent_norm,
    ):
        multi_win = this_scope_norm[:650]
        if re.search(
            r"(?:وهما صحيحان|وكلاهما صحيح|وهي صحيحه|فصحيح|الاول[^\.]{0,55}صحيح|الثاني[^\.]{0,55}صحيح|"
            r"اسناده صحيح|رجاله ثقات(?!.*(?:مرسل|منقطع|ضعيف)))",
            multi_win,
        ):
            return ArnautVerdict(
                grade_tier="sahih",
                grade_authenticated_by="شعيب الأرنؤوط",
                grade_note_ar=verdict_summary,
                is_mawquf_hint=is_mawquf,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=is_mursal,
                verdict_footnote_raw=chosen[:400],
            )
        if re.search(r"(?:الاول[^\.]{0,55}حسن|الثاني[^\.]{0,55}حسن|اسناده حسن|فحسن)", multi_win):
            return ArnautVerdict(
                grade_tier="hasan",
                grade_authenticated_by="شعيب الأرنؤوط",
                grade_note_ar=verdict_summary,
                is_mawquf_hint=is_mawquf,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=is_mursal,
                verdict_footnote_raw=chosen[:400],
            )
    if re.search(
        r"\b(?:اسناده حسن|واسناده حسن|حديث حسن|حسن لغيره|حسن بطرقه|جيد لغيره|حسن الحديث في المتابعات|وبا?قي رجاله ثقات)\b",
        first_two_norm,
    ):
        # If narrator bio also states a clear flaw ('له أوهام / خالفه / ليس بالقوي / متهم') -> check weak/mukhtalaf!
        if re.search(r"(?:له اوهام|وقد خالفه|قد خالفه|ليس بالقوي|متهم بالكذب|تغير حفظه|ضعفه|سيي الحفظ|مختلف فيه|لم يرو عنه غير|لم نعرفه|ولم يوثقه غير)", first_two_norm):
            auths = _extract_authenticators(this_scope_norm)
            weaks = _extract_weakeners(
                this_scope_norm, compiler_name=compiler_name, compiler_weakened=compiler_weakened
            )
            if auths:
                return ArnautVerdict(
                    grade_tier="mukhtalaf",
                    grade_authenticated_by="، ".join(auths[:4]),
                    grade_weakened_list=weaks,
                    grade_note_ar=verdict_summary,
                    is_mawquf_hint=is_mawquf,
                    is_maqtu_hint=is_maqtu,
                    is_mursal_hint=is_mursal,
                    verdict_footnote_raw=chosen[:400],
                )
        else:
            return ArnautVerdict(
                grade_tier="hasan",
                grade_authenticated_by="شعيب الأرنؤوط",
                grade_note_ar=verdict_summary,
                is_mawquf_hint=is_mawquf,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=is_mursal,
                verdict_footnote_raw=chosen[:400],
            )
    # Guard against falsely dropping a narrator critique that explicitly says 'لكن تابعه [صدوقان/ثقات]' (#749)
    # or 'يعتبر به في المتابعات، وقد تابعه' (#3856)!
    if re.search(
        r"(?:(?:لكن تابعه|وقد تابعه|قد توبع|له متابع)[^\.]{0,120}(?:صدوق|ثقه|ثقات|حسن)|"
        r"يعتبر به في المتابعات[،,]?\s+وقد تابعه)",
        first_two_norm,
    ):
        return ArnautVerdict(
            grade_tier="hasan",
            grade_authenticated_by="شعيب الأرنؤوط (بالمتابعة)",
            grade_note_ar=verdict_summary,
            is_mawquf_hint=is_mawquf,
            is_maqtu_hint=is_maqtu,
            is_mursal_hint=is_mursal,
            verdict_footnote_raw=chosen[:400],
        )
    if re.search(
        r"(?:\bاسناده ضعيف\b|\bواسناده ضعيف\b|\bوهو اسناد ضعيف\b|\bحديث ضعيف\b|\bضعيف جدا\b|\bضعيفان\b|\bضعيف يعتبر به\b|"
        r"\bضعفه\b|\bمنكر\b|\bموضوع\b|\bمرسل\b|\bمنقطع\b|ليس بالقوي|متهم بالكذب|وقد خولف في متنه|"
        r"قد خالفه|تغير حفظه|له بعض الاوهام|له اوهام|مجهول الحال|اختلط باخره|انفرد بوصل هذا الحديث|"
        r"قال البوصيري:\s*هذا اسناد فيه[^\.]{1,50}(?:مجهول|ضعيف|متروك|كذاب)|"
        r"اضطراب[^\.]{0,75}ورجح المرسل|"
        r"هو كما قال المولف[^\.]{0,70}(?:ضعيف|مجهول|منقطع|مرسل|منكر))",
        first_two_norm,
    ):
        # First check full this_scope_norm for explicit Arna'ut self-upgrade (e.g. #4818 'وحديث ابن عباس: صحيح لغيره')!
        if not NEGATED_UPGRADE_RE.search(this_scope_norm) and SELF_UPGRADE_SAHIH_RE.search(this_scope_norm):
            return ArnautVerdict(
                grade_tier="sahih",
                grade_authenticated_by="شعيب الأرنؤوط",
                grade_note_ar=verdict_summary,
                is_mawquf_hint=is_mawquf,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=is_mursal,
                verdict_footnote_raw=chosen[:400],
            )
        # Partial authentication of a clause in the same opening sentence (e.g. '#3061 إقطاع النبي... صحيح، وأما... فليس يصح')
        if re.search(r"\bصحيح\b", first_sent_norm) and not re.search(r"(?:ليس بصحيح|غير صحيح|لا يصح)", first_sent_norm[:60]):
            weaks = _extract_weakeners(
                this_scope_norm, compiler_name=compiler_name, compiler_weakened=compiler_weakened
            )
            return ArnautVerdict(
                grade_tier="mukhtalaf",
                grade_authenticated_by="شعيب الأرنؤوط (لأصل القصة/جزء المتن)",
                grade_weakened_list=weaks,
                grade_note_ar=verdict_summary,
                is_mawquf_hint=is_mawquf,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=is_mursal,
                verdict_footnote_raw=chosen[:400],
            )
        auths = _extract_authenticators(this_scope_norm)
        weaks = _extract_weakeners(
            this_scope_norm, compiler_name=compiler_name, compiler_weakened=compiler_weakened
        )
        if auths or (
            re.search(r"(?:الكاشف[^\.]{0,15}ثقه|ذكره ابن حبان في الثقات)", first_two_norm)
            and not re.search(r"(?:منقطع|مرسل|لم يسمع)", first_two_norm)
        ):
            if not auths:
                auths = ["الذهبي/ابن حبان"]
            return ArnautVerdict(
                grade_tier="mukhtalaf",
                grade_authenticated_by="، ".join(auths[:4]),
                grade_weakened_list=weaks,
                grade_note_ar=verdict_summary,
                is_mawquf_hint=is_mawquf,
                is_maqtu_hint=is_maqtu,
                is_mursal_hint=is_mursal,
                verdict_footnote_raw=chosen[:400],
            )
        return ArnautVerdict(
            grade_tier="daif_consensus",
            grade_weakened_list=weaks,
            grade_note_ar=verdict_summary,
            drop_reason="body_weak_no_auth",
            is_mawquf_hint=is_mawquf,
            is_maqtu_hint=is_maqtu,
            is_mursal_hint=is_mursal,
            verdict_footnote_raw=chosen[:400],
        )

    # Check if a recognized scholar explicitly authenticated THIS hadith in the opening bio (e.g. #4014 'وحسن الترمذي حديثه هذا')
    bio_auths = _extract_authenticators(first_two_norm)
    if bio_auths:
        return ArnautVerdict(
            grade_tier="hasan",
            grade_authenticated_by="، ".join(bio_auths[:4]),
            grade_note_ar=verdict_summary,
            is_mawquf_hint=is_mawquf,
            is_maqtu_hint=is_maqtu,
            is_mursal_hint=is_mursal,
            verdict_footnote_raw=chosen[:400],
        )

    # Check if footnote explicitly attributes THIS hadith to Sahih al-Bukhari or Sahih Muslim
    # (strictly excluding non-Sahih works like Muslim's 'التمييز' or Bukhari's 'التاريخ'/'الضعفاء'/'الأدب المفرد'!)
    if re.search(
        r"(?:هو في\s*\"?صحيح (?:البخاري|مسلم)|"
        r"(?:اخرجه|اخرج|وهو في|رواه)[^\.]{0,95}\b(?:البخاري(?!\s+في\s+\"?(?:التاريخ|الضعفاء|الادب|خلق))|"
        r"مسلم(?!\s+في\s+\"?التمييز)))",
        first_sent_norm,
    ):
        return ArnautVerdict(
            grade_tier="sahih",
            grade_authenticated_by="أخرجه الشيخان/أحدهما (بتخريج الأرنؤوط)",
            grade_note_ar=verdict_summary,
            is_mawquf_hint=is_mawquf,
            is_maqtu_hint=is_maqtu,
            is_mursal_hint=is_mursal,
            verdict_footnote_raw=chosen[:400],
        )

    # Check trailing 'وانظر ما قبله' / 'وانظر الحديث السالف' at end of an editorial/takhrij note
    if prev_verdict is not None and prev_verdict.grade_tier != "unknown" and re.search(
        r"(?:وانظر ما قبله|وانظر الحديث السالف|وانظر تمام الكلام عليه|انظر ما قبله)", first_two_norm
    ):
        return ArnautVerdict(
            grade_tier=prev_verdict.grade_tier,
            grade_authenticated_by=prev_verdict.grade_authenticated_by,
            grade_weakened_list=list(prev_verdict.grade_weakened_list),
            grade_note_ar=verdict_summary,
            drop_reason=prev_verdict.drop_reason,
            is_mawquf_hint=is_mawquf or prev_verdict.is_mawquf_hint,
            is_maqtu_hint=is_maqtu or prev_verdict.is_maqtu_hint,
            is_mursal_hint=is_mursal or prev_verdict.is_mursal_hint,
            needs_prev_inherit=True,
            verdict_footnote_raw=chosen[:400],
        )

    return ArnautVerdict(
        grade_tier="unknown",
        grade_note_ar=verdict_summary,
        is_mawquf_hint=is_mawquf,
        is_maqtu_hint=is_maqtu,
        is_mursal_hint=is_mursal,
        verdict_footnote_raw=chosen[:400],
    )
