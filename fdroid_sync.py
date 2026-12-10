"""Bounded, independent F-Droid refresh. Inputs/outputs are private checkpoint data."""
import argparse, base64, csv, json, os, re
from io import BytesIO
from pathlib import Path

import fdroid_feed as feed
from artwork import embedded_icon
from PIL import Image

ROOT = Path(__file__).resolve().parent
DATA = ROOT/'fdroid_data'
SOURCES={'fdroid':(feed.BASE,feed.PIN,'CIARANG',DATA),
         'izzy':(feed.IZZY_BASE,feed.IZZY_PIN,'NEBO',ROOT/'izzy_data')}

def page_for(source,pkg):
    return ('https://apt.izzysoft.de/fdroid/index/apk/'+pkg if source=='izzy' else 'https://f-droid.org/packages/'+pkg+'/')

def exclusions(source):
    path=SOURCES[source][3]/'excluded.json'
    return json.loads(path.read_bytes()) if path.is_file() else {}


def tools():
    if s:=os.getenv('COREFETCH_APKSIGNER'):
        a=os.getenv('COREFETCH_AAPT','')
        if Path(s).is_file() and a and Path(a).is_file():
            return Path(s),Path(a)
    home=os.getenv('ANDROID_HOME') or os.getenv('ANDROID_SDK_ROOT')
    sdk=Path(home)/'build-tools' if home else None
    picks=[] if sdk is None else [p for p in sdk.glob('*') if re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',p.name)]
    for p in sorted(picks,key=lambda v:tuple(map(int,v.name.split('.'))),reverse=True):
        if (p/'lib/apksigner.jar').is_file() and (p/'aapt2').is_file():
            return p/'lib/apksigner.jar',p/'aapt2'
    return None

def approvals(source='fdroid'):
    with (SOURCES[source][3]/'reviewed.csv').open(encoding='utf-8-sig') as f:
        return {r['package']:r for r in csv.DictReader(f) if r['verification']=='verified' and r['role_hint'] in feed.ROLES
                and feed.PK.fullmatch(r['package']) and feed.HEX.fullmatch(r['sha256']) and feed.HEX.fullmatch(r['signer_sha256'])}

def compact(raw):
    if not raw: return ''
    if trusted:=embedded_icon(raw):return trusted
    old=Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS=2_000_000
    try:
        with Image.open(BytesIO(base64.b64decode(raw.split(',',1)[1],validate=True))) as im:
            if im.format not in ('PNG','JPEG','WEBP') or im.width*im.height>2_000_000:return ''
            size=im.convert('RGBA')
            size.thumbnail((176,176),Image.Resampling.LANCZOS)
            for quality in (84,72,60,48):
                b=BytesIO();size.save(b,'WEBP',quality=quality,method=4)
                s='data:image/webp;base64,'+base64.b64encode(b.getvalue()).decode()
                if valid:=embedded_icon(s): return valid
    except (OSError,ValueError,Image.DecompressionBombError):
        return ''
    finally:
        Image.MAX_IMAGE_PIXELS=old
    return ''

def sync(old,base,*,download=None,entry_bytes=None,index_bytes=None,verification_tools=None,source='fdroid'):
    source_base,pin,alias,data=SOURCES[source]
    if download is None:
        def download(url,limit): return feed.fetch(url,limit,source_base)
    if entry_bytes is None:entry_bytes=download(source_base+'/entry.jar',128_000)
    entry=feed.signed_entry(entry_bytes,pin,alias)
    digest=entry['index']['sha256']; stamp=entry['timestamp']
    if old.get('timestamp',0)>stamp:raise ValueError('Signed repository snapshot would roll the feed back')
    prior_rows={r['package']:r for r in old.get('rows',[])}
    unchanged=old.get('digest')==digest and isinstance(old.get('candidates'),dict)
    if unchanged:
        candidates=old['candidates']
    else:
        if index_bytes is None:index_bytes=download(source_base+'/index-v2.json',entry['index']['size'])
        candidates=feed.extract(feed.load_index(entry,index_bytes),{p:r['apk'].get('sha256') for p,r in prior_rows.items()},source_base)
    approved=approvals(source)
    checked0=old.get('checked',{})
    attempts=old.get('attempts',{}) if unchanged else {}
    accepted,queue,downloads,checked=feed.review(candidates,approved,base,checked0,verification_tools,download,budget=3,attempts=attempts,source_base=source_base,excluded=exclusions(source),keep_same_project=True)
    cache=old.get('icons',{})
    seeds=json.loads((data/'icons.json').read_bytes())
    icons={}; rows=[]; art_budget=4
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        for c,seed in accepted:
            pkg=c['package']
            before=cache.get(pkg,{})
            bundled=seeds.get(pkg,{})
            key=c['iconSHA'] or c['sha256']
            art=embedded_icon(before.get('icon')) if before.get('key')==key else ''
            if not art and bundled.get('sha256')==c['sha256']:art=embedded_icon(bundled.get('icon')) or ''
            if not art and art_budget and c.get('icon'):
                art_budget-=1
                art=compact(feed.icon(c,Path(d),download))
            if not art:
                art=embedded_icon(before.get('icon')) or ''
                if art: key=before.get('key')
            if art:icons[pkg]={'key':key,'icon':art}
            item=feed.row(c,seed,art)
            if feed.repo(c['source']):
                from urllib.parse import urlsplit
                link=urlsplit(c['source'])
                if link.scheme=='https' and not link.username and not link.password:
                    item['sourceType']='source_available'
            item['apk']['signerSha256']=c['signer']
            item['apk']['sha256']=c['sha256']
            item['roleSource']=source+'_docs'
            if source=='izzy':
                item['distribution']=source
                item['releaseTag']='izzy:'+str(c['versionCode'])
                item['releaseUrl']=page_for(source,pkg)
                item['apk']['download']=source_base+c['apkPath']
                item['longDescription']=seed.get('evidence') or item['shortDescription']
            rows.append(item)
    next_attempts={}
    retained=0
    for q in queue:
        pkg=q['package']; c=candidates.get(pkg,{})
        if c:
            q.update(name=c['name'],version=c['version'],source=c['source'],repositoryUrl=page_for(source,pkg))
            if source=='fdroid':q['fdroidUrl']=q['repositoryUrl']
        if q['status'] in ('apk_check_failed','changed_awaiting_apk_check'):
            next_attempts[pkg]=attempts.get(pkg,0)+int(q['status']=='apk_check_failed')
            previous=prior_rows.get(pkg)
            if previous and c.get('oldApkStillPresent')==previous['apk'].get('sha256'):
                rows.append(previous)
                if pkg in cache:icons[pkg]=cache[pkg]
                retained+=1
    new={x['package'] for x in rows}-prior_rows.keys()

    stats={'status':'ok','indexRead':not unchanged,'active':len(rows),'new':len(new),'apkDownloads':downloads,
           'iconsAvailable':sum(bool(x['embeddedIcon']) for x in rows),'reviewCount':len(queue),
           'verificationToolsAvailable':bool(verification_tools),'lastSignedBuildRetained':retained}
    return {'timestamp':stamp,'digest':digest,'candidates':candidates,'checked':{**checked0,**checked},
            'icons':icons,'rows':rows,'review':queue,'stats':stats,'attempts':next_attempts}

def available(state,github_apps,pending,source='fdroid'):
    """GitHub wins all possible overlaps; no presumed compatibility or auto-merges."""
    approved=approvals(source)
    blocked=exclusions(source)
    candidates=state.get('candidates',{})
    base=[*github_apps,*pending]
    return [r for r in state.get('rows',[]) if r['package'] in approved and r['package'] not in blocked and r.get('distribution')==source and (candidate:=candidates.get(r['package']))
            and candidate['signer']==approved[r['package']]['signer_sha256'] and not feed.conflicts(candidate,base)]

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ('input','result'):cli.add_argument('--'+k,type=Path,required=True)
    for k in ('entry','index'):cli.add_argument('--'+k,type=Path)
    cli.add_argument('--source',choices=SOURCES,default='fdroid')
    a=cli.parse_args()
    source_base=SOURCES[a.source][0]
    d=json.loads(a.input.read_bytes())
    def with_fixture(url,limit):
        if a.index and url==source_base+'/index-v2.json':
            return a.index.read_bytes()
        return feed.fetch(url,limit,source_base)
    target=sync(d['old'],d['base'],download=with_fixture,entry_bytes=a.entry.read_bytes() if a.entry else None,
                verification_tools=tools(),source=a.source)
    tmp=a.result.with_suffix('.tmp')
    tmp.write_text(json.dumps(target,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    tmp.replace(a.result)

if __name__=='__main__': main()
