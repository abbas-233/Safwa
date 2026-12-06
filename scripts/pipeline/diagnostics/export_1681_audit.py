from __future__ import annotations

import html
import json
from pathlib import Path

from scripts.pipeline.common_arabic import ISNAD_LEAK_RE
from scripts.pipeline.local_dedupe import deduplicate_within_book
from scripts.pipeline.parsers.p_1681_bukhari import BukhariParser


def main() -> None:
    staged_rows = [
        json.loads(line)
        for line in Path("data/staged/01_1681_bukhari.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    leaks = [r for r in staged_rows if ISNAD_LEAK_RE.search(r["matn_clean"][:80])]
    print(f"=== ALL {len(leaks)} ISNAD_LEAK CASES ===")
    for i, r in enumerate(leaks, 1):
        hnum = r["hadith_num"]
        vol = r["vol"]
        pg = r["page_num"]
        sah = r["sahabi_name"]
        nt = r["narration_type"]
        matn = r["matn_original"].replace("\n", " ")
        print(f"{i}. #{hnum} (v{vol}/p{pg} | {nt} | sah={sah or '—'}): {matn[:220]}")

    parser = BukhariParser()
    raw_items = parser.parse()
    res = deduplicate_within_book(raw_items, slug="bukhari", max_audit_samples=10000)
    near_pairs = [p for p in res.sample_merged_pairs if p["reason"] == "near_exact"]

    by_num = {}
    for it in raw_items:
        if it.hadith_num and it.hadith_num not in by_num:
            by_num[it.hadith_num] = it

    cards: list[str] = []
    for idx, p in enumerate(near_pairs, 1):
        a_num = p["a_num"]
        b_num = p["b_num"]
        sim = p["similarity"]
        lr = p["length_ratio"]
        a_it = by_num.get(a_num)
        b_it = by_num.get(b_num)
        a_full = html.escape(a_it.matn_original if a_it else p["a_snippet"])
        b_full = html.escape(b_it.matn_original if b_it else p["b_snippet"])
        a_sah = html.escape((a_it.sahabi_name if a_it else "") or "—")
        b_sah = html.escape((b_it.sahabi_name if b_it else "") or "—")
        a_loc = f"جـ {a_it.vol} / ص {a_it.page_num}" if a_it else ""
        b_loc = f"جـ {b_it.vol} / ص {b_it.page_num}" if b_it else ""
        a_ch = html.escape(a_it.chapter_ar if a_it else "")
        b_ch = html.escape(b_it.chapter_ar if b_it else "")
        cards.append(
            f"""
    <div class="card" data-sim="{sim}" data-len="{lr}">
      <div class="card-head">
        <span class="badge idx">#{idx}</span>
        <span class="badge sim">التشابه: {sim:.3f}</span>
        <span class="badge len">نسبة الطول: {lr:.3f}</span>
        <span class="nums">حديث {html.escape(str(a_num))} ({html.escape(a_loc)}) ⇄ حديث {html.escape(str(b_num))} ({html.escape(b_loc)})</span>
      </div>
      <div class="grid">
        <div class="col">
          <div class="meta">الرواية أ — رقم {html.escape(str(a_num))} | الصحابي: {a_sah}</div>
          <div class="ch">{a_ch}</div>
          <div class="txt">{a_full}</div>
        </div>
        <div class="col">
          <div class="meta">الرواية ب — رقم {html.escape(str(b_num))} | الصحابي: {b_sah}</div>
          <div class="ch">{b_ch}</div>
          <div class="txt">{b_full}</div>
        </div>
      </div>
    </div>"""
        )

    html_doc = f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>مراجعة جميع أزواج الدمج شبه الحرفي ({len(near_pairs)}) — صحيح البخاري (1681)</title>
<style>
  body {{ font-family: "Segoe UI", Tahoma, Arial, sans-serif; background:#0f172a; color:#e2e8f0; margin:0; padding:24px; line-height:1.8; }}
  .wrap {{ max-width:1280px; margin:auto; }}
  h1 {{ color:#38bdf8; margin:0 0 8px; font-size:1.55rem; }}
  .sub {{ color:#94a3b8; margin-bottom:18px; font-size:0.95rem; }}
  .bar {{ display:flex; gap:12px; flex-wrap:wrap; margin-bottom:20px; position:sticky; top:0; background:#0f172a; padding:12px 0; border-bottom:1px solid #334155; z-index:10; }}
  input, select {{ background:#1e293b; color:#f8fafc; border:1px solid #475569; border-radius:8px; padding:8px 12px; font-size:0.95rem; }}
  input {{ flex:1; min-width:240px; }}
  .card {{ background:#1e293b; border:1px solid #334155; border-radius:12px; padding:14px 16px; margin-bottom:14px; }}
  .card-head {{ display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:10px; border-bottom:1px solid #334155; padding-bottom:8px; }}
  .badge {{ padding:2px 9px; border-radius:999px; font-size:0.82rem; font-weight:700; }}
  .idx {{ background:#334155; color:#f8fafc; }}
  .sim {{ background:#065f46; color:#a7f3d0; }}
  .len {{ background:#1e3a8a; color:#bfdbfe; }}
  .nums {{ color:#fbbf24; font-weight:600; font-size:0.92rem; }}
  .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; }}
  @media (max-width:800px) {{ .grid {{ grid-template-columns:1fr; }} }}
  .col {{ background:#0f172a; border:1px solid #334155; border-radius:8px; padding:10px 12px; }}
  .meta {{ color:#38bdf8; font-size:0.86rem; font-weight:700; }}
  .ch {{ color:#94a3b8; font-size:0.8rem; margin:2px 0 8px; }}
  .txt {{ font-size:1.04rem; color:#f1f5f9; white-space:pre-wrap; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>مراجعة جميع أزواج الدمج شبه الحرفي ({len(near_pairs)} زوجاً) — صحيح البخاري (1681)</h1>
  <div class="sub">العتبة المطبّقة في Stage A (2C): تشابه &ge; 0.90 ونسبة طول &ge; 0.85 — مرتبة افتراضياً بالأقل تشابهاً أولاً لتسهيل تدقيق الحالات الحدّية.</div>
  <div class="bar">
    <input id="q" type="search" placeholder="ابحث بكلمة أو رقم حديث أو صحابي..." oninput="filterCards()" />
    <select id="sort" onchange="sortCards()">
      <option value="asc">الأقل تشابهاً أولاً (الأفضل للتدقيق)</option>
      <option value="orig">الترتيب الأصلي</option>
      <option value="desc">الأعلى تشابهاً أولاً</option>
    </select>
    <span id="cnt" style="align-self:center;color:#94a3b8;"></span>
  </div>
  <div id="list">{"".join(cards)}</div>
</div>
<script>
const list = document.getElementById("list");
const origOrder = Array.from(list.children);
function updateCount() {{
  const vis = Array.from(list.children).filter(c => c.style.display !== "none").length;
  document.getElementById("cnt").textContent = "المعروض: " + vis + " / " + origOrder.length;
}}
function filterCards() {{
  const q = document.getElementById("q").value.trim();
  for (const c of list.children) {{
    c.style.display = (!q || c.textContent.includes(q)) ? "" : "none";
  }}
  updateCount();
}}
function sortCards() {{
  const mode = document.getElementById("sort").value;
  let arr = mode === "orig" ? [...origOrder] : Array.from(list.children);
  if (mode === "asc") arr.sort((a,b) => parseFloat(a.dataset.sim) - parseFloat(b.dataset.sim));
  if (mode === "desc") arr.sort((a,b) => parseFloat(b.dataset.sim) - parseFloat(a.dataset.sim));
  for (const el of arr) list.appendChild(el);
  filterCards();
}}
sortCards();
</script>
</body>
</html>"""

    out = Path("docs/reports/structure/01_1681_near_exact_392.html")
    out.write_text(html_doc, encoding="utf-8")
    print(f"\nWrote HTML with {len(near_pairs)} near_exact pairs -> {out} ({out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
