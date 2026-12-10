import html
import json
from urllib.parse import urlparse

def render(out,stats,apps):
    esc=html.escape
    def link(url,label):
        u=urlparse(url or '')
        return f'<a href="{esc(url)}" rel="noopener noreferrer">{esc(label)}</a>' if u.scheme=='https' and u.netloc in {'github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'} else ''
    rows=[]
    for x in apps:
        role=x['shizukuRole']
        kind=x['sourceType']
        rows.append(f'<tr data-role="{esc(role)}" data-kind="{esc(kind)}"><td><strong>{esc(x["name"])}</strong><small dir="ltr">{esc(x["package"])}</small></td>'
                    f'<td>{esc(kind)}</td><td>{esc(role)}</td><td dir="ltr">{esc(x["releaseTag"])}</td>'
                    f'<td>{link(x.get("releaseUrl"),"Release")} {link(x["apk"].get("download"),"APK")}</td></tr>')
    count=stats['sourceTypes']
    tiles=[
        ('إجمالي التطبيقات',stats['totalApps']),('مفتوحة المصدر',count['open_source']),
        ('بلا سورس علني ظاهر',count['no_source_found']),('تحتاج مراجعة',stats['reviewEntries']),
        ('مستودعات جديدة',stats['newRepositories']),('تطبيقات جديدة',stats['newApps']),('مستودعات جرى فحصها',stats['checked']),
    ]
    cards=''.join(f'<div class="tile"><strong>{v}</strong>{k}</div>' for k,v in tiles)
    names=('catalog.json','report.json','runs.json','review.json','fdroid-review.json','izzy-review.json','open-source.json','no-source-found.json','source-unverified.json')
    nav=' '.join(f'<a href="{n}">{n}</a>' for n in names)
    page="""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>تقرير فهرس Shizuku</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#0c1424;color:#e6eefb;font:16px/1.6 system-ui,sans-serif}main{max-width:1100px;margin:auto;padding:24px 14px}h1,h2{line-height:1.3}p{color:#aabacf}.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px}.tile{display:grid;background:#16243c;border:1px solid #253950;border-radius:14px;padding:14px}.tile strong{font-size:26px;color:#92f0d3}nav{display:flex;flex-wrap:wrap;gap:12px;padding:20px 0}a{color:#91d9ff}input,select{padding:10px;background:#16243c;color:white;border:1px solid #365675;border-radius:8px;margin:0 0 8px}.table{overflow:auto}table{width:100%;border-collapse:collapse;text-align:start}td,th{text-align:start;padding:10px;border-bottom:1px solid #253950}small{display:block;color:#aabacf;overflow-wrap:anywhere}
</style></head><body><main><h1>تقرير فهرس Shizuku</h1>
<p>@@STATUS@@ · <time dir="ltr">@@DATE@@</time></p>
<section class="tiles">@@CARDS@@</section>
<nav dir="ltr" aria-label="بيانات JSON">@@NAV@@</nav>
<h2>التطبيقات المثبت دعمها</h2>
<input id="query" aria-label="ابحث" placeholder="ابحث بالاسم أو الحزمة">
<select id="role" aria-label="دور Shizuku"><option value="">كل الأدوار</option><option value="mandatory">إلزامي</option><option value="optional">اختياري</option><option value="secondary">ثانوي</option></select>
<select id="kind" aria-label="حالة السورس"><option value="">كل حالات السورس</option><option value="open_source">مفتوح المصدر</option><option value="no_source_found">بلا سورس ظاهر</option><option value="source_available">السورس متاح</option><option value="source_unverified">غير مؤكد</option></select>
<p id="visible"></p>
<div class="table"><table><thead><tr><th>التطبيق</th><th>السورس</th><th>الدور</th><th>وسم الإصدار</th><th>الروابط</th></tr></thead><tbody>@@ROWS@@</tbody></table></div></main>
<script>
const q=document.getElementById('query'), role=document.getElementById('role'), kind=document.getElementById('kind'), shown=document.getElementById('visible');
function filter(){let n=0;for(const r of document.querySelectorAll('tbody tr')){r.hidden=!(r.textContent.toLowerCase().includes(q.value.trim().toLowerCase())&&(!role.value||role.value===r.dataset.role)&&(!kind.value||kind.value===r.dataset.kind));if(!r.hidden)n++;}shown.textContent='النتائج: '+n;}
q.addEventListener('input',filter);role.addEventListener('change',filter);kind.addEventListener('change',filter);filter();
</script></body></html>"""
    vals={'STATUS': 'اكتمل المرور الأول' if stats['bootstrapComplete'] else 'الفهرسة الأولى ما زالت جارية',
          'DATE':esc(stats['at']),'CARDS':cards,'NAV':nav,'ROWS':''.join(rows)}
    import re
    page=re.sub(r'@@([A-Z]+)@@',lambda m: vals[m[1]],page)
    (out/'index.html').write_text(page)
