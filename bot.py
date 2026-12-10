"""CoreFetch incremental catalog. Run python bot.py --help."""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse as u
import urllib.request as req
import zipfile
from pathlib import Path

TOPICS = ('shizuku','shizucorefetch')
REPO = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z')
SIZE = 350*1024**2
from artwork import web_art, embedded_icon, ARTWORK_REV
import review_context as rc
import catalog_metrics as cm
from developer_metadata import developer_profile
from manifest_permissions import copy_manifest_fields, sdk_levels, sanitize as clean_permissions
from experimental_releases import BETA as EXPERIMENTAL_TAG, stage_beta, beta_priority, stable_review_file
from apk_signatures import verify_signers, verified_signers, signing_fields, signer_relation, keep_unchanged_binary, distribution_choices, without_unsafe_downloads, command as signer_command

ROOT = Path(__file__).resolve().parent
API = 'https://api.github.com'
ANDROID = re.compile(r'[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)+\Z')
DEBUG = re.compile(r'(?:^|[-_.])(?:debug|unsigned|snapshot|nightly|beta|alpha|rc\d*|test|split|androidtest)(?:[-_.]|$)',re.I)
D = dt.timedelta

class Stop(Exception):
    pass

class NoRedirect(req.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def date(now=None):
    return (now or dt.datetime.now(dt.timezone.utc)).date()

def obj(p, fallback=None):
    return json.loads(p.read_text()) if p.exists() else fallback

def save(p,data):
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+'.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    tmp.replace(p)

def trusted(url, asset=False):
    a=u.urlparse(url)
    return a.scheme=='https' and a.netloc in (('github.com','release-assets.githubusercontent.com','objects.githubusercontent.com','codeload.github.com','raw.githubusercontent.com','user-images.githubusercontent.com') if asset else ('api.github.com',))

class Github:
    def __init__(self,token,max_requests,deadline):
        self.token=token
        self.budget=max_requests
        self.calls=0
        self.deadline=deadline
        self.opener=req.build_opener(NoRedirect())
    def check(self):
        if time.monotonic()>=self.deadline or self.calls>=self.budget:
            raise Stop('Run budget reached; unfinished work will resume')
    def open(self,url,api=False,etag=None):
        self.check()
        for _ in range(5):
            if not trusted(url,not api):
                raise ValueError('Unexpected URL host')
            h={'User-Agent':'Shizuku-Catalog/1.0'}
            if api:
                self.calls+=1
                h['Accept']='application/vnd.github+json'
                if self.token:
                    h['Authorization']='Bearer '+self.token
                if etag:
                    h['If-None-Match']=etag
            try:
                return self.opener.open(req.Request(url,headers=h),timeout=25)
            except urllib.error.HTTPError as e:
                if e.code in (301,302,303,307,308) and e.headers.get('Location'):
                    url=u.urljoin(url,e.headers['Location'])
                    api=trusted(url)
                    continue
                if api and (e.code in (429,403) or (e.headers.get('X-RateLimit-Remaining')=='0' and e.code!=304)):
                    raise Stop(f'GitHub limited requests ({e.code}); checkpoint saved') from None
                raise
        raise ValueError('Too many redirects')
    def get(self,path,etag=None):
        try:
            with self.open(API+path,True,etag) as r:
                payload=r.read(32*1024**2+1)
                if len(payload)>32*1024**2:
                    raise ValueError('API response exceeds limit')
                return json.loads(payload),r.headers.get('ETag')
        except urllib.error.HTTPError as e:
            if e.code==304:
                return None,etag
            if e.code in (404,409,451):
                return None,None
            raise
    def download(self,url,path,limit):
        used=0
        digest=hashlib.sha256()
        with self.open(url) as r, path.open('wb') as f:
            while chunk:=r.read(1024**2):
                self.check()
                used+=len(chunk)
                if used>limit:
                    raise ValueError('Download exceeds size limit')
                digest.update(chunk)
                f.write(chunk)
        return digest.hexdigest()
    def raw(self,url,limit=200_000):
        try:
            with self.open(url) as r:
                b=r.read(limit+1)
                return b.decode('utf-8','replace') if len(b)<=limit else ''
        except urllib.error.HTTPError as e:
            if e.code==404:
                return ''
            raise

def randata():
    return {'schemaVersion':1,'repos':{},'discovery':[], 'coverageWarnings':[], 'history':[]}

def discover(api,st,now):
    pending=st['discovery']
    if not pending:
        # Full topic scan periodically to find new topic assignments on old repositories.
        full=(not st.get('fullDate') or (now-dt.date.fromisoformat(st['fullDate'])).days>=7)
        since=dt.date(2008,1,1) if full else dt.date.fromisoformat(st.get('discoveryDate',str(now)))-D(days=3)
        st['discoveryMode']='full' if full else 'recent'
        st['discoveryTarget']=str(now)
        pending.extend([{'topic':t,'field':'created' if full else 'pushed','a':str(since),'b':str(now),'page':1} for t in TOPICS])
    for _ in range(16):
        if not pending:
            break
        job=pending[0]
        q=f'topic:{job["topic"]} fork:false {job["field"]}:{job["a"]}..{job["b"]}'
        data,_=api.get('/search/repositories?'+u.urlencode({'q':q,'sort':'updated','order':'asc','page':job['page'],'per_page':100}))
        if not data or data.get('incomplete_results'):
            return
        a,b=(dt.date.fromisoformat(job[k]) for k in ('a','b'))
        if data['total_count']>1000 and a<b:
            m=a+(b-a)//2
            pending[:1]=[dict(job,b=str(m),page=1),dict(job,a=str(m+D(days=1)),page=1)]
            continue
        if data['total_count']>1000:
            warning='Search cap reached: '+q
            if warning not in st['coverageWarnings']:
                st['coverageWarnings'].append(warning)
        for repo in data['items']:
            register(st,repo)
            known=st['repos'].get(str(repo.get('id')))
            if known is not None and known.pop('docDiscoveryOnly',False):
                known['last']=0
        if job['page']*100>=min(data['total_count'],1000) or len(data['items'])<100:
            pending.pop(0)
        else:
            job['page']+=1
    if not pending:
        st['discoveryDate']=st['discoveryTarget']
        if st['discoveryMode']=='full':
            st['fullDate']=st['discoveryTarget']

def register(st,repo):
    name=repo['full_name']
    if repo.get('private') or not REPO.fullmatch(name) or name.split('/')[-1] in ('.','..'):
        return
    row=st['repos'].setdefault(str(repo['id']),{'last':0})
    lic=(repo.get('license') or {}).get('spdx_id')
    old_repo=row.get('repo') or {}
    old_topics=old_repo.get('topics')
    row['repo']={'name':name,'description':repo.get('description') or '', 'branch':repo.get('default_branch') or 'main','license':lic,'pushed':repo.get('pushed_at'),'created':repo.get('created_at')}
    if old_repo.get('name','').casefold()==name.casefold():
        cm.copy_count(row['repo'],'githubStars',old_repo.get('githubStars'))
    cm.copy_count(row['repo'],'githubStars',repo.get('stargazers_count'))
    if isinstance(repo.get('topics'),list):
        row['repo']['topics']=rc.topics(repo['topics'])
    elif isinstance(old_topics,list):
        row['repo']['topics']=old_topics

def seeds(api,st):
    for p in sorted((ROOT/'submissions').glob('*.json')):
        data=obj(p)
        name=data['repository']
        if not REPO.fullmatch(name) or name.split('/')[-1] in ('.','..'):
            raise ValueError('Invalid repository in '+p.name)
        key=hashlib.sha256((p.name+json.dumps(data,sort_keys=True)).encode()).hexdigest()
        if key in st.get('submissions',[]):
            continue
        repo,_=api.get('/repos/'+name)
        if repo:
            register(st,repo)
            row=st['repos'].get(str(repo['id']))
            if row is not None:
                row['submission']={k: data[k] for k in ('role','evidence','package','shizuku_usage') if isinstance(data.get(k),str)}
                row['last']=0
                row.pop('docDiscoveryOnly',None)
                row.pop('etag',None)
                st.setdefault('submissions',[]).append(key)

def apk_assets(rel):
    if rel.get('draft') or rel.get('prerelease') or EXPERIMENTAL_TAG.search(str(rel.get('tag_name') or '')):
        return []
    return sorted((a for a in rel.get('assets',[]) if a['name'].lower().endswith('.apk') and not DEBUG.search(a['name']) and 0<a.get('size',0)<=SIZE
                   and a.get('state')=='uploaded' and trusted(a.get('browser_download_url',''),True)),
                  key=lambda a:(not bool(re.search('universal|release',a['name'],re.I)),a['name']))
def fingerprint(rel,a):
    return [rel['id'],rel['tag_name'],a['id'],a.get('digest'),a.get('updated_at'),a.get('size'),a['name']]

def inspect(kind,path):
    r=subprocess.run([sys.executable,str(ROOT/'inspect_app.py'),kind,str(path)],capture_output=True,text=True,
                     env={k:v for k,v in os.environ.items() if k in {'PATH','LANG','PYTHONPATH','VIRTUAL_ENV','HOME'}},timeout=120)
    if r.returncode:
        raise ValueError(f'{kind} analyzer exited {r.returncode}')
    data=json.loads(r.stdout)
    if data.get('error'):
        raise ValueError(data['error'])
    return data

def raw_url(repo,ref,path):
    return 'https://raw.githubusercontent.com/'+repo+'/'+u.quote(ref,safe='')+'/'+u.quote(path,safe='/')

def shorten(v,n=6000):
    return v.strip()[:n] if isinstance(v,str) else ''

def image(value,repo,ref):
    value=shorten(value,1024)
    if not value:
        return None
    try:
        parsed=u.urlparse(value)
    except ValueError:
        return None
    if parsed.scheme=='https' and parsed.hostname and not parsed.username and not parsed.password and not any(c.isspace() for c in value):
        return web_art(value)
    if re.match(r'^[a-zA-Z0-9_./ -]+$',value) and not value.startswith('/') and '..' not in Path(value).parts:
        return web_art(raw_url(repo,ref,value))
    return None

_DISPLAY_FIELDS=('name','shortDescription','longDescription','icon','banner','category','screenshots')
_DISPLAY_RANK={'shizu_store.json':0,'Fastlane':1,'README':2,'repository asset':3}
_DISPLAY_REV=6


def publisher_entry(raw,pack):
    """A display override must belong to the exact released application ID."""
    try:
        obj=json.loads(raw or '{}')
    except (ValueError,RecursionError):
        return {}
    matched=[]
    for item in obj if isinstance(obj,list) else [obj]:
        if not isinstance(item,dict):
            continue
        ids=[item[k] for k in ('package_name','packageName','applicationId') if k in item]
        if ids and all(isinstance(v,str) and v==pack for v in ids):
            matched.append(item)
    return matched[0] if len(matched)==1 else {}


def readme_name(value):
    val=rc.clean(value,130).replace(chr(96),"").strip('# *')
    val=re.sub(r'\s*[\[(]v?\d+(?:\.\d+){1,3}(?:[-.][\w.]+)?[\])]\s*$','',val,flags=re.I)
    match=re.match(r'^(.{2,45}?)\s+(?:[-–—|]|:)\s+(.{17,})$',val)
    return (match.group(1).strip() if match else val)[:90]


def publisher_details(entry, repo, ref):
    def fields(value):
        if not isinstance(value,dict): return {}
        out={}
        for k in ('short_description','detailed_description','developer_message','developer_name','category','app_website','icon_url','banner_url'):
            if k in ('icon_url','banner_url'):
                v=image(value.get(k),repo,ref)
            else:
                v=shorten(value.get(k),6000 if k=='detailed_description' else 280 if k=='short_description' else 1000)
            if v:out[k]=v
        return out
    output={}
    if base:=fields({k:entry.get(k) for k in ('app_website','developer_message')}):
        output['default']=base
    langs=entry.get('locales')
    if isinstance(langs,dict):
        for k,value in list(langs.items())[:22]:
            if isinstance(k,str) and re.fullmatch(r'[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8}){0,3}',k):
                if data:=fields(value):output[k]=data
    return output


_FASTLANE_DESC_FIELDS={'short_description.txt':('shortDescription',280),'full_description.txt':('longDescription',6000)}
_FASTLANE_TAG=re.compile(r'[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8}){0,3}\Z')
_FASTLANE_PREFIX=re.compile(r'(?:[A-Za-z0-9_.-]+/)*\Z')

def fastlane_archive_text(path,metadata_paths):
    """Read small description files from the source ZIP already downloaded for inspection."""
    wanted={p for p in metadata_paths if p.rsplit('/',1)[-1] in _FASTLANE_DESC_FIELDS
            and len(p)<=500 and all(part not in ('','.','..') for part in p.split('/'))}
    output={}
    # Bound cached source text; no extraction to disk, no extra upstream request.
    remaining=128_000
    try:
        with zipfile.ZipFile(path) as archive:
            for entry in archive.infolist():
                _,_,relative=entry.filename.partition('/')
                if relative not in wanted or relative in output or entry.is_dir():
                    continue
                if not 0<entry.file_size<=min(remaining,12_000):
                    continue
                with archive.open(entry) as stream:
                    buf=stream.read(entry.file_size+1)
                if len(buf)==entry.file_size:
                    output[relative]=buf.decode('utf-8','replace').lstrip('\ufeff')
                    remaining-=len(buf)
                if remaining==0:
                    break
    except (OSError,ValueError,RuntimeError,NotImplementedError,zipfile.BadZipFile):
        return None # Keep the ordinary optional raw metadata fallback.
    return output


def fastlane_description_paths(paths,pack,modules,owned_fields=()):
    """Never infer a description from ambiguous repo-wide metadata."""
    packages={pkg for mod in modules.values() for pkg in mod.get('ids',[])}
    candidates={}
    for path in paths:
        if not isinstance(path,str) or len(path)>500 or any(p in ('','.','..') for p in path.split('/')):
            continue
        parts=path.split('/')
        if len(parts)<3 or parts[-1] not in _FASTLANE_DESC_FIELDS or not _FASTLANE_TAG.fullmatch(parts[-2]):
            continue
        field,max_len=_FASTLANE_DESC_FIELDS[parts[-1]]
        if field in owned_fields:
            continue  # A populated base manifest field wins even without a translation.
        priority=2
        if parts[:-2]==['metadata',pack]:
            priority=0
        elif parts[:-2]==['metadata'] and len(packages)<=1 and (not packages or pack in packages):
            pass
        elif parts[-5:-2]==['fastlane','metadata','android']:
            prefix='/'.join(parts[:-5])
            if prefix and not _FASTLANE_PREFIX.fullmatch(prefix+'/'):
                continue
            owner=modules.get(prefix or '.',{}).get('ids',[])
            if owner==[pack]:
                priority=1
            elif len(packages)>1 or (packages and pack not in packages):
                continue  # Ambiguous repo-wide metadata cannot describe sibling apps.
        else:
            continue
        locale=parts[-2].replace('_','-').lower()
        candidates.setdefault((locale,field),[]).append((priority,path,max_len))
    return candidates

def fastlane_descriptions(paths,pack,modules,owned_fields,read):
    """Public description fallback only; never establishes identity or verification."""
    candidates=fastlane_description_paths(paths,pack,modules,owned_fields)
    supported=('en','ar','zh','cs','de','es','fr','hi','it','ja','pt','ru','tr')
    def lang_order(lang):
        base=lang.split('-')[0]
        return (supported.index(base) if base in supported else len(supported),lang!=base,lang)
    output={}
    remaining=32
    text_budget=16000
    for lang in sorted({k[0] for k in candidates},key=lang_order)[:18]:
        for field in ('shortDescription','longDescription'):
            for _,path,max_len in sorted(set(candidates.get((lang,field),[])))[:2]:
                if not remaining:
                    return output
                remaining-=1
                if value:=shorten(read(path),max_len):
                    cost=len(value.encode('utf-8'))
                    if cost<=text_budget:
                        output.setdefault(lang,{})[field]=value
                        text_budget-=cost
                    break
    return output


def metadata(api,repo,ref,pack,src):
    name=repo['name']
    branch=repo['branch']
    source_text=src.get('fastlane_text')
    fetched={}
    def at(path):
        if isinstance(source_text,dict) and path.rsplit('/',1)[-1] in _FASTLANE_DESC_FIELDS:
            return source_text.get(path,'')
        if path not in fetched:
            fetched[path]=api.raw(raw_url(name,ref,path))
        return fetched[path]
    default=publisher_entry(api.raw(raw_url(name,branch,'shizu_store.json')),pack)
    release=publisher_entry(at('shizu_store.json'),pack) if ref!=branch else default
    custom=release|default
    out={'name': name.split('/')[-1], 'shortDescription':repo['description'],'longDescription':'','changelog':'','icon':None,'banner':None,'declaredRequiresShizuku':None,'sources':{}}
    for entry,pin in ((release,ref),(default,branch)):
        for lang,values in publisher_details(entry,name,pin).items():
            out.setdefault('publisherDetails',{}).setdefault(lang,{}).update(values)
    profile={}
    for entry,pin in ((release,ref),(default,branch)):
        raw=entry.get('developer')
        if not isinstance(raw,dict):continue
        clean=developer_profile({**raw,'banner_url':image(raw.get('banner_url'),name,pin)})
        socials={**profile.get('socials',{}),**clean.pop('socials',{})}
        profile.update(clean)
        if socials:profile['socials']=socials
    if profile:out['developerProfile']=profile
    # Fill missing fields only, in precedence order.
    names={
        'name':('name','app_name','title'), 'shortDescription':('short_description','shortDescription','summary'),
        'longDescription':('detailed_description','long_description','full_description','description','longDescription'),
        'icon':('icon','icon_url','iconUrl'), 'banner':('banner','banner_url','bannerUrl','featureGraphic'),
        'changelog':('changelog','changes','release_notes'),
    }
    got=set()
    def add(k,val,label,source_ref=None):
        if k=='name' and label=='README':
            val=readme_name(val)
        val=image(val,name,source_ref or ref) if k in {'icon','banner'} else shorten(val,110 if k=='name' else 6000)
        if val and k not in got:
            out[k]=val
            out['sources'][k]=label
            got.add(k)
    for k in names:
        candidates_for_field=((release,ref),(default,branch)) if k=='changelog' else ((default,branch),(release,ref))
        # Blank fields or a wrong package in one file must not hide the other.
        for fields,pin in candidates_for_field:
            for alias in names[k]:
                add(k,fields.get(alias),'shizu_store.json',pin)
    declared=custom.get('requires_shizuku')
    if isinstance(declared,bool):
        out['declaredRequiresShizuku']=declared
    for k in ('category','developer_message','app_website','donate_url'):
        for entry in (default,release):
            value=shorten(entry.get(k),1000)
            if not value:
                continue
            out[k]=value
            if k=='category':
                out['sources'][k]='shizu_store.json'
            break
    for k in ('min_sdk','target_sdk','min_shizuku_version'):
        if type(custom.get(k)) is int and 0<custom[k]<100000000:
            out[k]=custom[k]
    for manifest,pin in ((default,branch),(release,ref)):
        if isinstance(manifest.get('screenshots'),list):
            images=[link for v in manifest['screenshots'][:20] if (link:=image(v,name,pin))]
            if images:
                out['screenshots']=images
                out['sources']['screenshots']='shizu_store.json'
                break
    if isinstance(custom.get('tags'),list):
        out['tags']=[v for tag in custom['tags'][:15] if (v:=shorten(tag,40))]
    if isinstance(custom.get('open_source'),bool):
        out['declaredOpenSource']=custom['open_source']
    paths=src.get('metadata_paths',[])
    candidates=[p for p in paths if re.search(r'(?:fastlane/metadata/android|metadata/'+re.escape(pack)+r')/',p) or re.match(r'^metadata/[a-z]{2,3}(?:-[A-Z]{2})?/',p)]
    locale=lambda p: (not bool(re.search(r'/en(?:-US|-GB)?/',p)),p)
    description_paths=fastlane_description_paths(paths,pack,src.get('modules',{}))
    for k,f in [('name','title.txt'),('shortDescription','short_description.txt'),('longDescription','full_description.txt')]:
        opts=sorted([p for p in candidates if p.endswith('/'+f)],key=locale) if k=='name' else [
            path for _,_,path in sorted((loc not in ('en','en-us','en-gb'),priority,path)
                for (loc,field),choices in description_paths.items() if field==k for priority,path,_ in choices)]
        # A blank preferred translation is not a reason to skip populated ones.
        for path in opts[:4]:
            if k in got:break
            add(k,at(path),'Fastlane')
    owned={k for k in ('shortDescription','longDescription') if out['sources'].get(k)=='shizu_store.json'}
    if localized:=fastlane_descriptions(paths,pack,src.get('modules',{}),owned,at):
        out['fastlaneDescriptions']=localized
    for k,pattern in [('icon',r'/images/icon\.'),('banner',r'/images/featureGraphic\.')]:
        opts=sorted([p for p in candidates if re.search(pattern,p,re.I)],key=locale)
        for path in opts[:4]:
            if k in got:break
            add(k,path,'Fastlane')
    if not out.get('screenshots'):
        # Do not mix screenshots from several locales into one gallery.
        groups={}
        known_packages={pkg for mod in src.get('modules',{}).values() for pkg in mod.get('ids',[])}
        for path in sorted(candidates,key=locale):
            if len(known_packages)>1 and f'metadata/{pack}/' not in path:
                continue
            if re.search(r'/images/(?:phoneScreenshots|sevenInchScreenshots|tenInchScreenshots|tvScreenshots)/[^/]+[.](?:png|jpe?g|webp)$',path,re.I):
                if url:=image(path,name,ref):
                    groups.setdefault(path.split('/images/',1)[0],[]).append(url)
        if groups:
            out['screenshots']=list(dict.fromkeys(next(iter(groups.values()))))[:20]
            out['sources']['screenshots']='Fastlane'
    logs=[p for p in candidates if re.search(r'/changelogs/\d+\.txt$',p)]
    return out,add,at,got,logs

def add_display_fallbacks(api,repo,ref,src,add,at,got):
    name=repo['name']
    branch=repo['branch']
    if any(f not in got for f in ('name','shortDescription','longDescription','icon','banner')):
        readme_ref=ref
        readme=at('README.md') or at('readme.md')
        if not readme and ref!=branch:
            readme=api.raw(raw_url(name,branch,'README.md'))
            readme_ref=branch
        intro=re.sub(r'<!--.*?-->|!\[[^\]]*\]\([^)]*\)|<[^>]+>', '', readme,flags=re.S)
        lines=[l.strip() for l in intro.splitlines() if l.strip() and not l.lstrip().startswith(('>','[','```'))]
        if lines and lines[0].startswith('#'):
            add('name',lines[0].lstrip('# '),'README')
        paragraphs=[l for l in lines if not l.startswith(('#','-','*','|')) and len(l)>30]
        if paragraphs:
            add('shortDescription',paragraphs[0][:180],'README')
            add('longDescription','\n\n'.join(paragraphs[:12]),'README')
        for label,url in re.findall(r'!\[([^\]]*)\]\(([^\s)]+)',readme):
            for field in ('icon','banner'):
                # Query parameters such as logo=github do not identify artwork.
                try:
                    location=u.urlsplit(url).path
                except ValueError:
                    continue
                if re.search('logo|icon' if field=='icon' else 'banner|featureGraphic',label+' '+location,re.I):
                    add(field,url,'README',readme_ref)
    for p in src.get('icon_paths',[]):
        lower=p.lower()
        add('banner' if 'banner' in lower or 'featuregraphic' in lower else 'icon',p,'repository asset')


def role(src,apk,submission):
    if apk['package'] in {'moe.shizuku.privileged.api','rikka.shizuku'}:
        return 'no_signal',{'reason':'Shizuku service itself is not a client app'}
    modules=src.get('modules',{})
    queue=[prefix for prefix,m in modules.items() if apk['package'] in m['ids']]
    fallback_binding=False
    if not queue and 'ShizukuProvider' in apk['manifest'] and not src.get('truncated'):
        matched=[prefix for prefix,m in modules.items() if not m['ids']
                 and m.get('fallbackIds')==[apk['package']] and m.get('android')
                 and m['calls'] and 'ShizukuProvider' in m['manifest']]
        if len(matched)==1:
            queue=matched
            fallback_binding=True
    seen=set()
    mod=[]
    while queue:
        prefix=queue.pop()
        if prefix in seen or prefix not in modules:
            continue
        seen.add(prefix)
        m=modules[prefix]
        if m['ids'] and apk['package'] not in m['ids']:
            continue
        mod.append(m)
        queue.extend(d.lstrip(':').replace(':','/') for d in m.get('deps',[]))
    source_calls=[x for m in mod for x in m['calls']]
    source_signals=[x for m in mod for x in m['manifest']]
    alt={k:v for m in mod for k,v in m['alts'].items()}
    alt.update(apk['alts'])
    evidence={'sourceCalls':source_calls,'sourceManifest':sorted(set(source_signals)),
              'apkManifest':apk['manifest'],'dexCalls':apk['calls'],'otherEngines':alt,'dexComplete':apk['dexComplete']}
    obfuscated_only=(not source_calls and not apk['calls'] and apk.get('dexComplete')
                     and apk.get('obfuscatedCalls') and 'ShizukuProvider' in apk['manifest'])
    if obfuscated_only:
        evidence['dexCalls']=apk['obfuscatedCalls']
        evidence['dexCallBasis']='Obfuscated Shizuku service call from Android permission flow'
    used=bool((source_calls or evidence['dexCalls']) and (source_signals or apk['manifest'] or evidence['dexCalls']))
    if not used:
        return ('review' if (apk['manifest'] or source_signals or source_calls or not apk['dexComplete']) else 'no_signal'), evidence
    # Role declarations are accepted only from maintainer-reviewed, merged submissions,
    # not topic/README free text or the coarse requires_shizuku boolean.
    override=submission.get('role')
    if override in {'mandatory','optional','secondary'} and submission.get('package')==apk['package'] and submission.get('evidence','').strip():
        evidence['roleBasis']='reviewed submission: '+submission['evidence'][:500]
        return override,evidence
    if obfuscated_only:
        evidence['roleBasis']='Shizuku integration verified; dependency role not established'
        return 'review',evidence
    if fallback_binding:
        evidence['sourceBinding']='matched_release_application_id_fallback'
        evidence['roleBasis']='Shizuku integration verified in matching release source; usage scope not established'
        return 'review',evidence
    if alt:
        evidence['roleBasis']='Other runtime engine detected; functional scope is inferred'
        return 'optional',evidence
    if source_calls and apk['dexComplete'] and not src.get('truncated'):
        evidence['roleBasis']='No supported alternative engine found in matching source or DEX; inferred'
        return 'mandatory',evidence
    evidence['roleBasis']='Shizuku integration verified; dependency role not established'
    return 'review',evidence

OPEN_LICENSES=set('0BSD Apache-2.0 MIT MIT-0 BSD-2-Clause BSD-3-Clause GPL-2.0-only GPL-2.0-or-later GPL-3.0-only GPL-3.0-or-later LGPL-2.1-only LGPL-2.1-or-later LGPL-3.0-only LGPL-3.0-or-later AGPL-3.0-only AGPL-3.0-or-later MPL-2.0 EPL-1.0 EPL-2.0 ISC Unlicense Zlib EUPL-1.2'.split())
def source_kind(src,pack,license):
    mods=src.get('modules',{}).values()
    if any((m['code'] or m.get('deps')) and pack in m['ids'] for m in mods):
        return 'open_source' if license in OPEN_LICENSES else 'source_available'
    if any(m['code'] and m.get('android') for m in mods) or src.get('error') or src.get('truncated'):
        return 'source_unverified'
    return 'no_source_found'

SOURCE_PARSER_REV = 1


def needs_source_refresh(row):
    # Existing results with potentially useful but unmatched source are revisited
    # once. Do not empty the binary cache or rescan the rest of the catalog.
    return (row.get('sourceParserRev') != SOURCE_PARSER_REV
            and any(e.get('reason') == 'Static evidence or role needs review' for e in row.get('reviews', []))
            and any(not m.get('ids') and m.get('calls') and 'ShizukuProvider' in m.get('manifest', [])
                    for m in (row.get('source') or {}).get('modules', {}).values()))


def obsolete_dex_keys(row):
    if row.get('apps'):
        return set()
    candidates={e.get('package') for e in row.get('reviews', [])
                if e.get('reason') == 'Static evidence or role needs review'
                and not e.get('evidence', {}).get('dexCalls')
                and 'ShizukuProvider' in e.get('evidence', {}).get('apkManifest', [])}
    return {key for key,b in row.get('binaryCache', {}).items()
            if b.get('package') in candidates and not b.get('error')
            and b.get('dexComplete') is True and not b.get('dexEvidenceRev')}


from publisher_role import declared_profiles, proven_usage
from usage_scope import addon_feature

PUBLISHER_ROLE_REV = 2
_CONTEXT_ROLE_SOURCES={'publisher','release_docs'}


def release_scope(row,ref=None):
    docs=(row.get('reviewContext') or {}).get('secondaryFeature')
    sha=row.get('sourceSha')
    if (not isinstance(docs,dict) or not isinstance(sha,str) or not re.fullmatch('[a-f0-9]{40}',sha)
            or docs.get('commit')!=sha or docs.get('tag')!=(ref if ref is not None else row.get('sourceRef'))):
        return {}
    return docs


def role_metadata_key(row):
    r=row['repo']
    return [PUBLISHER_ROLE_REV,r['name'],r['branch'],r['pushed'],release_scope(row)]


def role_metadata_candidates(row):
    return {e['package'] for e in row.get('reviews',[])
            if e.get('package') and proven_usage(e.get('evidence',{}))} | {
                a['package'] for a in row.get('apps',[]) if a.get('roleSource') in _CONTEXT_ROLE_SOURCES
                or (a['package'] in publisher_cache(row).get('profiles',{}) and proven_usage(a.get('evidence',{})))}


def needs_role_metadata(row):
    saved=row.get('publisherRoles') or {}
    return bool(role_metadata_candidates(row)) and (
        saved.get('key') != role_metadata_key(row) or saved.get('pending') is True)


def refresh_role_metadata(api,row):
    saved=row.get('publisherRoles') or {}
    key=role_metadata_key(row)
    if saved.get('key') == key:
        return saved.get('pending') is True
    cached=publisher_cache(row)
    profiles=cached.get('profiles')
    if not isinstance(profiles,dict):
        profiles=load_publisher_metadata(api,row)['profiles']

    targets=role_metadata_candidates(row)
    retry=bool(targets.intersection(profiles) or release_scope(row).get('package') in targets or
               any(a.get('roleSource') in _CONTEXT_ROLE_SOURCES for a in row.get('apps',[])))
    row['publisherRoles']={'key':key,'profiles':profiles,'pending':retry}
    return retry


def unsigned_pending_key(row):
    evidence_ids={e.get('package') for e in row.get('reviews',[])
                  if e.get('reason')=='Static evidence or role needs review' and proven_usage(e.get('evidence',{}))}
    return next((k for k,b in row.get('binaryCache',{}).items()
                 if b.get('package') in evidence_ids and not b.get('error') and not verified_signers(b)),None)


def check_repo(api,row,max_assets,stamp,refresh_source=True,refresh_dex=True,refresh_publisher=False,
               refresh_pending=False,refresh_beta=False,beta_budget=None):
    repo=row['repo']
    name=repo['name']
    source_refresh=refresh_source and needs_source_refresh(row)
    dex_refresh=obsolete_dex_keys(row) if refresh_dex else set()
    if refresh_pending and (pending_key:=unsigned_pending_key(row)) is not None:
        dex_refresh.add(pending_key)
    publisher_refresh=refresh_publisher and refresh_role_metadata(api,row)
    saved_roles=row.get('publisherRoles') or {}
    publisher_roles=saved_roles.get('profiles',{}) if saved_roles.get('key')==role_metadata_key(row) else {}
    if not refresh_publisher and needs_role_metadata(row) and any(a.get('roleSource') in _CONTEXT_ROLE_SOURCES for a in row.get('apps',[])):
        return 'role_metadata_pending'
    if (refresh_publisher and not publisher_refresh and not (source_refresh or dex_refresh)
            and stamp-row.get('last',0)<5400):
        return 'role_metadata_checked'
    availability_refresh=row.get('state')=='no_release_apk' and 'releaseAvailability' not in row
    rels,etag=api.get('/repos/'+name+'/releases?per_page=20',None if source_refresh or dex_refresh or publisher_refresh or availability_refresh or refresh_beta else row.get('etag'))
    if rels is None and etag and etag==row.get('etag'):
        return 'unchanged'
    rels=rels or []
    cm.update_downloads(row,rels)
    if beta_budget is not None:
        row['betaProbe']=stamp
        stage_beta(api,row,rels,beta_budget,inspect,role,proven_usage)
        cm.update_downloads(row,rels)
    eligible=[(rel,apk_assets(rel)) for rel in rels if apk_assets(rel)]
    if not eligible:
        beta_apk=any((rel.get('prerelease') or EXPERIMENTAL_TAG.search(str(rel.get('tag_name') or ''))) and not rel.get('draft')
                     and any(str(a.get('name','')).lower().endswith('.apk') and a.get('state')=='uploaded'
                             for a in rel.get('assets',[])) for rel in rels)
        row.update({'etag':etag,'apps':[],'reviews':[],'state':'no_release_apk',
                    'releaseAvailability':'prerelease_only' if beta_apk else 'no_stable_apk'})
        if publisher_refresh:
            saved_roles['pending']=False
        return 'no_release_apk'
    # The list is newest-first. Inspect one stable APK-bearing release; if its APKs
    # fail inspection, do not silently publish an older release as the new one.
    rel,assets=eligible[0]
    row.pop('releaseAvailability',None)
    marker=[fingerprint(rel,a) for a in assets]
    context=[repo['pushed'],repo['license'],row.get('submission')]
    if marker==row.get('marker') and context==row.get('context') and not row.get('retry') and not (source_refresh or dex_refresh or publisher_refresh):
        row['etag']=etag
        return 'unchanged'
    if row.get('workMarker')!=marker:
        row['binaryCache']=keep_unchanged_binary(row,marker)
        row['workMarker']=marker
        row['assetFailures']={}
        dex_refresh=set()
    cache=row.setdefault('binaryCache',{})
    ref=rel['tag_name']
    if source_refresh or row.get('sourceRef')!=ref or row.get('sourcePushed')!=repo['pushed'] or 'source' not in row:
        # Resolve exact tag. Do not use master/main source as release evidence.
        commit,_=api.get('/repos/'+name+'/commits/'+u.quote('refs/tags/'+ref,safe=''))
        sha=(commit or {}).get('sha','')
        src={}
        if re.fullmatch('[a-f0-9]{40}',sha):
            try:
                with tempfile.TemporaryDirectory() as d:
                    path=Path(d)/'source.zip'
                    api.download('https://codeload.github.com/'+name+'/zip/'+sha,path,160*1024**2)
                    src=inspect('source',path)
                    if not src.get('error') and (
                            texts:=fastlane_archive_text(path,src.get('metadata_paths',[]))) is not None:
                        src['fastlane_text']=texts
            except (OSError,ValueError,subprocess.TimeoutExpired) as e:
                src={'error':type(e).__name__}
        else:
            src={'error':'Tag source could not be resolved'}
        if source_refresh and src.get('error'):
            # Keep the previous source and public rows if this one-time refresh failed.
            raise ValueError('Source refresh failed: '+src['error'])
        row.update(sourceRef=ref,sourcePushed=repo['pushed'],source=src,sourceSha=sha,sourceParserRev=SOURCE_PARSER_REV)
    src=row['source']
    candidates={}
    reviews=[]
    previous={p['package']:p for p in row.get('apps',[])}
    withheld=set()
    unsafe_links=set()
    work=0
    retry=False
    for a in assets:
        key=str(a['id'])
        if key not in cache or key in dex_refresh:
            if work>=max_assets:
                retry=True
                if key not in cache:
                    continue
            else:
                work+=1
                # Do not replace prior evidence with a temporary download error.
                old_binary=cache.get(key)
                try:
                    with tempfile.TemporaryDirectory() as d:
                        path=Path(d)/'app.apk'
                        sha256=api.download(a['browser_download_url'],path,SIZE)
                        expected=a.get('digest')
                        if expected and expected.startswith('sha256:') and expected[7:].lower()!=sha256:
                            raise ValueError('APK hash mismatch')
                        if old_binary and old_binary.get('sha256') and old_binary['sha256']!=sha256:
                            raise ValueError('APK bytes changed without a new release fingerprint')
                        verified=verify_signers(path)
                        if verified['status']=='invalid':
                            raise ValueError('APK signature verification failed')
                        if verified['status']=='unavailable' and os.environ.get('COREFETCH_REQUIRE_APK_SIGNATURE')=='1':
                            raise ValueError('APK signature verifier unavailable')
                        binary=inspect('apk',path)
                        if verified['status']=='verified' or not (old_binary or {}).get('signatureStatus'):
                            binary.update(signing_fields(verified))
                        elif old_binary:
                            binary.update({k:old_binary[k] for k in ('signatureStatus','signerSha256Set') if k in old_binary})
                        if old_binary is not None and (binary.get('error') or not binary.get('dexComplete') or binary.get('package')!=old_binary.get('package')):
                            raise ValueError('APK recheck did not verify the saved package')
                        binary['sha256']=sha256
                        cache[key]=binary
                except (ValueError,OSError,subprocess.TimeoutExpired) as e:
                    if str(e) in ('APK signature verification failed','APK hash mismatch','APK bytes changed without a new release fingerprint'):
                        unsafe_links.add(a['browser_download_url'])
                    if old_binary is not None:
                        retry=True
                    else:
                        cache[key]={'error':str(e)[:180],'at':stamp,'attempts':1+row.setdefault('assetFailures',{}).get(key,0)}
                        row['assetFailures'][key]=cache[key]['attempts']
        b=cache[key]
        if b.get('error'):
            if b['error'] in ('APK signature verification failed','APK hash mismatch','APK bytes changed without a new release fingerprint'):
                unsafe_links.add(a['browser_download_url'])
            reviews.append({'asset':a['name'],'reason':b['error']})
            if b['attempts']<3:
                retry=True
                if stamp-b['at']>=3600:
                    cache.pop(key)
            continue
        if b['debuggable'] or b['split'] or b['testOnly']:
            reviews.append({'asset':a['name'],'reason':'APK is debuggable, a split, or test-only'})
            continue
        pack=b['package']
        classification,evidence=role(src,b,row.get('submission') or {})
        declared=publisher_roles.get(pack)
        profile={}
        role_source=''
        can_use_context=proven_usage(evidence) and not evidence.get('roleBasis','').startswith('reviewed submission:')
        if can_use_context and declared:
            classification=declared['role']
            profile={k:declared[k] for k in ('scope','feature','alternatives') if k in declared}
            role_source='publisher'
            evidence['roleBasis']='Publisher declared in matching shizu_store.json; Shizuku usage independently verified'
        elif can_use_context and (release_docs:=release_scope(row,ref)).get('package')==pack:
            classification='secondary'
            profile={'scope':'additional_feature','feature':release_docs['feature'],'alternatives':[],
                     'sourceCommit':release_docs['commit']}
            role_source='release_docs'
            evidence['roleBasis']='Versioned release docs isolate Shizuku to a disabled-by-default Android add-on; usage independently verified'
        if classification in {'no_signal','review'}:
            if classification=='review':
                item={'package':pack,'asset':a['name'],'reason':'Static evidence or role needs review',
                      'evidence':evidence,'releaseTag':ref,'releaseUrl':rel.get('html_url'),'download':a['browser_download_url']}
                if a['browser_download_url'] not in unsafe_links and proven_usage(evidence):
                    if safe_apk:=stable_review_file(name,ref,a,b):
                        item['verifiedApk']=safe_apk
                reviews.append(item)
            continue
        if pack in candidates:
            variant={k:v for k,v in zip(('name','id','download','size','sha256','versionCode','versionName'),(a['name'],a['id'],a['browser_download_url'],a['size'],b['sha256'],b['versionCode'],b['versionName']))}
            variant.update({k:b[k] for k in ('signatureStatus','signerSha256Set') if k in b})
            copy_manifest_fields(variant,b)
            candidates[pack]['variants'].append(variant)
            continue
        current_signer={k:b[k] for k in ('signatureStatus','signerSha256Set') if k in b}
        prior=previous.get(pack)
        if prior and signer_relation(prior.get('apk'),current_signer)=='different_signers':
            withheld.add(pack)
            if (prior.get('apk') or {}).get('download')==a['browser_download_url']:
                unsafe_links.add(a['browser_download_url'])
            reviews.append({'package':pack,'asset':a['name'],'reason':'APK signing key changed; previous build retained pending review',
                            'releaseTag':ref,'releaseUrl':rel.get('html_url')})
            continue
        docs,add,at,got,logs=metadata(api,repo,row.get('sourceSha') or ref,pack,src)
        ver=b['versionCode']
        log=next((p for p in sorted(logs,key=lambda s:('/en-US/' not in s,s)) if p.endswith('/'+str(ver)+'.txt')),None)
        if log and 'changelog' not in got:
            add('changelog',at(log),'Fastlane')
        add_display_fallbacks(api,repo,row.get('sourceSha') or ref,src,add,at,got)
        add('changelog',rel.get('body'),'GitHub Release')
        tagged=ref[1:] if re.match(r'^[vV]\d',ref) else ref
        candidates[pack]={
            **docs,'package':pack,'repository':name,'sourceType':source_kind(src,pack,repo['license']),
            'license':repo['license'],'shizukuRole':classification,'evidence':evidence,
            **({'embeddedIcon':b['embeddedIcon']} if embedded_icon(b.get('embeddedIcon')) else {}),
            **({'roleSource':role_source} if role_source else {}),
            **({'shizukuUsageScope':profile} if profile else {}),
            'releaseTag':ref,'version':tagged,'versionName':b['versionName'],'versionCode':b['versionCode'],
            'releaseUrl':rel.get('html_url'),'publishedAt':rel.get('published_at'),
            'apk':{'name':a['name'],'id':a['id'],'download':a['browser_download_url'],'size':a['size'],'sha256':b['sha256'],**current_signer},'variants':[]
        }
        copy_manifest_fields(candidates[pack]['apk'],b)
    # Keep the last good catalogue during partial processing and temporary failures.
    apps={**{k:previous[k] for k in withheld},**candidates}
    if retry or any(cache[str(a['id'])].get('error') for a in assets if str(a['id']) in cache):
        apps={**{p['package']:p for p in row.get('apps',[])},**apps}
    # A publisher can replace a file at the same release URL. Do not offer
    # an old URL as verified if it now resolves to an invalid or changed signer.
    if unsafe_links:
        apps={k:without_unsafe_downloads(v,unsafe_links) for k,v in apps.items()}
    row.update(marker=marker,context=context,etag=None if retry else etag,apps=list(apps.values()),reviews=reviews,
               state='partial' if retry else 'indexed' if apps else 'review' if reviews else 'no_signal',retry=retry)
    cm.update_downloads(row,rels)
    if publisher_refresh and not retry:
        saved_roles['pending']=False
    return row['state']

def publisher_packages(raw):
    try:
        manifest=json.loads(raw or '{}')
    except (ValueError,RecursionError):
        return []
    entries=manifest if isinstance(manifest,list) else [manifest]
    counts={}
    for entry in entries:
        if not isinstance(entry,dict):
            continue
        ids=[entry[k] for k in ('package_name','packageName','applicationId') if k in entry]
        if ids and all(isinstance(value,str) and value==ids[0] for value in ids) and ANDROID.fullmatch(ids[0]):
            counts[ids[0]]=counts.get(ids[0],0)+1
    return sorted(k for k,v in counts.items() if v==1)


def publisher_key(row):
    repo=row['repo']
    return [repo['name'],repo['branch'],repo['pushed']]


def publisher_cache(row):
    cached=row.get('publisherMetadata') or {}
    return cached if cached.get('key')==publisher_key(row) else {}


def load_publisher_metadata(api,row):
    repo=row['repo']
    raw=api.raw(raw_url(repo['name'],repo['branch'],'shizu_store.json'))
    packages=publisher_packages(raw)
    declared=declared_profiles(raw)
    cards={}
    for pkg in packages[:50]:
        item=publisher_entry(raw,pkg)
        card={}
        for name,aliases in {
            'name':('name','app_name','title'),
            'shortDescription':('short_description','shortDescription','summary'),
            'longDescription':('detailed_description','long_description','full_description','description','longDescription'),
            'icon':('icon','icon_url','iconUrl'),'banner':('banner','banner_url','bannerUrl','featureGraphic'),
        }.items():
            for alias in aliases:
                val=(image(item.get(alias),repo['name'],repo['branch']) if name in ('icon','banner')
                     else rc.clean(item.get(alias),{'name':100,'shortDescription':280,'longDescription':3200}[name]))
                if val:
                    card[name]=val
                    break
        if card:cards[pkg]=card
    row['publisherMetadata']={'key':publisher_key(row),'packages':packages,'cards':cards,
                              'profiles':{k:declared[k] for k in packages if k in declared},
                              'noticePackages':[k for k in packages if k in declared or
                                                publisher_entry(raw,k).get('requires_shizuku') is True]}
    return row['publisherMetadata']


def publisher_priority(row):
    packages=set(publisher_cache(row).get('packages',[]))
    if not packages:return 0
    known={a.get('package') for a in row.get('apps',[])}
    known.update(e.get('package') for e in row.get('reviews',[]))
    known.discard(None)
    if known:return 2 if packages.intersection(known) else 0
    # A well-formed file is an intake hint until an APK confirms its package.
    return 1


def prime_publisher_metadata(api,rows,stamp,max_checks=18):
    rows=[r for r in rows if r.get('last',0)==0 or r.get('apps') or r.get('reviews')
          or r.get('releaseAvailability')=='prerelease_only'
          or (r.get('betaReleaseRecord') or {}).get('status')=='verified']
    def stale(r):
        c=publisher_cache(r)
        return 'profiles' not in c or (bool(c.get('packages')) and 'cards' not in c) or (
            r.get('releaseAvailability')=='prerelease_only' and 'noticePackages' not in c)
    checks=0
    pending=[r for r in rows if stale(r)]
    def rank(r):
        # Rotate attempted repositories within each age tier, even on temporary faults.
        return (r.get('publisherMetadataProbe',0), not bool((r.get('publisherMetadata') or {}).get('packages')),
                'shizucorefetch' not in (r['repo'].get('topics') or []),bool(r.get('last')),r['repo']['name'].casefold())
    for row in sorted(pending,key=rank)[:max_checks]:
        api.check()
        checks+=1
        row['publisherMetadataProbe']=stamp
        try:
            load_publisher_metadata(api,row)
        except (ValueError,OSError,TimeoutError):
            pass
    return {'checked':checks,'waiting':sum(stale(r) for r in pending),
            'matched':sum(publisher_priority(r)==2 for r in rows),
            'unconfirmedHints':sum(publisher_priority(r)==1 for r in rows)}


def reserve_publisher_slots(rows,limit):
    if limit<=0:return []
    capable=sorted((r for r in rows if publisher_priority(r)>0),key=lambda r:-publisher_priority(r))[:max(1,limit//4)]
    reserved={id(r) for r in capable}
    return (capable+[r for r in rows if id(r) not in reserved])[:limit]


def refresh_publisher_badges(api,rows,max_checks=80):
    checked=0
    for row in rows:
        apps=row.get('apps',[])
        if not apps:
            continue
        cached=publisher_cache(row)
        if not cached and checked<max_checks:
            checked+=1
            try:
                cached=load_publisher_metadata(api,row)
            except (ValueError,OSError,TimeoutError):
                pass
        packages=set(cached.get('packages',[]))
        for app in apps:
            app['publisherMetadataMatched']=app['package'] in packages


def display_key(row,tag):
    r=row['repo']
    return [_DISPLAY_REV,r['name'],r['branch'],r.get('pushed'),tag,
            row.get('sourceSha') if row.get('sourceRef')==tag else None]


def refresh_cached_display(api,rows,max_apps=24):
    """Refresh static display fields on saved entries independently of release scan."""
    due=[]
    for row in rows:
        present={a['package']:a for a in row.get('apps',[])}
        entries={e['package']:e for e in rc.eligible_entries(row) if e['package'] not in present}
        for pack,target in (present|entries).items():
            tag=target.get('releaseTag')
            if not tag:
                continue
            key=display_key(row,tag)
            old=(row.get('displayRefresh') or {}).get(pack,{})
            if old.get('key')==key:
                continue
            bias=pack in (row.get('publisherMetadata') or {}).get('packages',[])
            official=(target.get('sources') or {}).get('name')=='shizu_store.json'
            missing=not web_art(target.get('icon')) and not embedded_icon(target.get('embeddedIcon'))
            due.append(((not bias,official,not missing,row['repo']['name'],pack),row,pack,tag,present.get(pack)))
    changed=0
    # Old checkpoints list paths but do not carry the text extracted from the ZIP.
    # Backfill at most four of those apps per run without re-downloading APKs.
    uncached_locales=0
    for _,row,pack,tag,app in sorted(due,key=lambda rec:rec[0]):
        if changed>=max_apps:
            break
        api.check()
        repo=row['repo']
        pinned=row.get('sourceRef')==tag
        ref=(row.get('sourceSha') if pinned else None) or tag
        src=(row.get('source') or {}) if pinned else {}
        if not isinstance(src.get('fastlane_text'),dict) and fastlane_description_paths(
                src.get('metadata_paths',[]),pack,src.get('modules',{})):
            if uncached_locales>=4:
                continue
            uncached_locales+=1
        try:
            docs,add,at,got,_=metadata(api,repo,ref,pack,src)
            add_display_fallbacks(api,repo,ref,src,add,at,got)
        except (OSError,ValueError,TimeoutError):
            continue
        now_sources=docs['sources']
        fields={k:docs[k] for k in _DISPLAY_FIELDS if docs.get(k) and k in now_sources}
        cache=row.setdefault('displayRefresh',{})
        if len(cache)>=40 and pack not in cache:
            cache.pop(next(iter(cache)))
        cache[pack]={'key':display_key(row,tag),'fields':fields}
        if app is not None:
            if docs.get('fastlaneDescriptions'):
                app['fastlaneDescriptions']=docs['fastlaneDescriptions']
            elif pinned:
                app.pop('fastlaneDescriptions',None)
            if docs.get('publisherDetails'):
                app['publisherDetails']=docs['publisherDetails']
            else:
                app.pop('publisherDetails',None)
            if docs.get('developerProfile'):
                app['developerProfile']=docs['developerProfile']
            else:
                app.pop('developerProfile',None)
            if docs.get('adProposals'):app['adProposals']=docs['adProposals']
            else:app.pop('adProposals',None)
            old_sources=app.setdefault('sources',{})
            for k,v in fields.items():
                old_rank=_DISPLAY_RANK.get(old_sources.get(k),10)
                new_rank=_DISPLAY_RANK.get(now_sources[k],10)
                if new_rank<=old_rank or not app.get(k) or (k=='icon' and icon_source_bad(row,app.get('icon'))):
                    app[k]=v
                    old_sources[k]=now_sources[k]
        changed+=1
    return changed


def icon_source_bad(row,url):
    return bool(url and ((row.get('iconSourceChecks') or {}).get(url) or {}).get('bad'))


def refresh_icon_sources(api,rows,stamp,max_checks=8):
    """Check a few cached GitHub links, without fetching third-party/unknown hosts."""
    rows=list(rows)
    probes={}
    for row in rows:
        for app in list(row.get('apps',[]))+[review_card(row,e,allow_rejected=True) for e in rc.eligible_entries(row)]:
            if not app:
                continue
            url=web_art(app.get('icon'))
            if not url or u.urlsplit(url).hostname not in ('github.com','raw.githubusercontent.com'):
                continue
            last=(row.get('iconSourceChecks') or {}).get(url,{})
            if stamp-last.get('at',0)>=(86400 if last.get('bad') else 7*86400):
                probes.setdefault(url,[]).append((row,last))
    for url,entries in sorted(probes.items(),key=lambda item:min(p.get('at',0) for _,p in item[1]))[:max_checks]:
        api.check()
        bad=None
        try:
            with api.open(url) as reply:
                mime=reply.headers.get_content_type()
                first=reply.read(180)
            if mime.startswith('image/'):
                bad=False
            elif mime=='text/html' and not first.lstrip().startswith((b'<svg',b'<?xml')):
                bad=True
            elif first.strip().lower().startswith((b'404: not found',b'410: gone')):
                bad=True
        except urllib.error.HTTPError as e:
            if e.code in (404,410):
                bad=True
        except (OSError,ValueError):
            pass
        for row,prior in entries:
            cache=row.setdefault('iconSourceChecks',{})
            if len(cache)>=24 and url not in cache:
                cache.pop(next(iter(cache)))
            cache[url]={'at':stamp,'bad':prior.get('bad',False) if bad is None else bad}
    for row in rows:
        for app in row.get('apps',[]):
            if icon_source_bad(row,app.get('icon')):
                app['iconSourceRejected']=True
            else:
                app.pop('iconSourceRejected',None)


def refresh_missing_artwork(api,rows,max_apps=10,max_bytes=240*1024**2,for_review=False):
    """Backfill official APK icons a few per round; never re-run APK classification."""
    pending=[]
    seeds=obj(ROOT/'artwork-seeds.json',{})
    seeded=0
    published=set()
    if for_review:
        rows=list(rows)
        published={a['package'] for r in rows for a in r.get('apps',[])}
    for row in rows:
        targets=(review_card(row,e) for e in rc.eligible_entries(row) if e['package'] not in published) if for_review else row.get('apps',[])
        for app in targets:
            if not app or embedded_icon(app.get('embeddedIcon')):
                continue
            if web_art(app.get('icon')) and not icon_source_bad(row,app.get('icon')) and (app.get('sources') or {}).get('icon')!='README':
                continue
            asset=app.get('apk') or {}
            sha=asset.get('sha256','')
            size=asset.get('size')
            url=asset.get('download','')
            key=str(asset.get('id'))
            repo=row['repo']['name']
            if (not isinstance(sha,str) or not re.fullmatch(r'[a-f0-9]{64}',sha)
                    or type(size) is not int or not 0<size<=min(max_bytes,SIZE)
                    or not trusted(url,True) or not u.urlsplit(url).path.lower().endswith('.apk')
                    or not url.startswith('https://github.com/'+repo+'/releases/download/')):
                continue
            binary=row.get('binaryCache',{}).get(key)
            cached_seed=seeds.get(sha) or {}
            if cached_seed.get('package')==app['package'] and (intro:=embedded_icon(cached_seed.get('icon'))):
                app['embeddedIcon']=intro
                if binary and binary.get('sha256')==sha and binary.get('package')==app['package']:
                    binary.update(artworkRev=ARTWORK_REV,embeddedIcon=intro)
                seeded+=1
                continue
            attempt=(row.get('artworkChecks') or {}).get(sha) or {}
            if isinstance(binary,dict) and binary.get('sha256')==sha and binary.get('artworkRev')==ARTWORK_REV:
                if intro:=embedded_icon(binary.get('embeddedIcon')):
                    app['embeddedIcon']=intro
                continue
            if attempt.get('rev')==ARTWORK_REV and (attempt.get('done') or attempt.get('tries',0)>=2):
                if intro:=embedded_icon(attempt.get('icon')):
                    app['embeddedIcon']=intro
                continue
            pending.append((row,app,key,attempt,url,sha,size))
    # Deal with identified wrong badges before records lacking artwork altogether.
    pending.sort(key=lambda x:(bool(x[3]),not bool(x[1].get('icon')),x[6],x[1]['package']))
    used=0
    runs=0
    recovered=seeded
    for row,app,key,attempt,url,sha,size in pending:
        if runs>=max_apps:
            break
        if used+size>max_bytes:
            continue
        api.check()
        used+=size
        runs+=1
        state=row.setdefault('artworkChecks',{})
        if len(state)>=24 and sha not in state:
            state.pop(next(iter(state)))
        try:
            with tempfile.TemporaryDirectory() as d:
                path=Path(d)/'release.apk'
                if api.download(url,path,size)!=sha:
                    raise ValueError('APK hash differs from scanner record')
                data=inspect('icon',path)
                if data.get('package')!=app['package']:
                    raise ValueError('APK package differs from scanner record')
                result=embedded_icon(data.get('embeddedIcon'))
        except (OSError,ValueError,subprocess.TimeoutExpired):
            state[sha]={'rev':ARTWORK_REV,'tries':attempt.get('tries',0)+1}
            continue
        state[sha]={'rev':ARTWORK_REV,'done':True,'icon':result}
        # Keep later metadata-only scans from dropping the prepared icon.
        if b:=row.get('binaryCache',{}).get(key):
            if b.get('sha256')==sha and b.get('package')==app['package']:
                b.update(artworkRev=ARTWORK_REV,embeddedIcon=result)
        if result:
            app['embeddedIcon']=result
            recovered+=1
    return recovered


def refresh_manifest_permissions(api,rows,max_apps=8,max_bytes=192*1024**2):
    """One bounded migration, hashed against existing approved GitHub assets.
    Never changes admission, signer evidence or release selection.
    """
    due=[]
    for row in rows:
        repo=row['repo']['name']
        checks=row.get('permissionChecks',{})
        for app in row.get('apps',[]):
            for order,asset in enumerate([app.get('apk') or {},*app.get('variants',[])]):
                sha=asset.get('sha256')
                size=asset.get('size')
                url=asset.get('download')
                if not (isinstance(sha,str) and re.fullmatch(r'[0-9a-f]{64}',sha)
                        and type(size) is int and 0<size<=max_bytes
                        and cm.release_asset_key(repo,app.get('releaseTag'),asset.get('name'),url)):
                    continue
                binary=(row.get('binaryCache') or {}).get(str(asset.get('id'))) or {}
                saved=checks.get(sha,{})
                if binary.get('sha256')==sha and binary.get('package')==app['package']:
                    copy_manifest_fields(asset,binary)
                same_package=saved.get('package')==app['package']
                if same_package:
                    copy_manifest_fields(asset,saved)
                if (clean_permissions(asset.get('manifestPermissions')) is not None
                        and len(sdk_levels(asset))==2):
                    continue
                # This migration has its own attempt counter so prior permission-only
                # checks do not prevent collecting SDK metadata for a saved APK.
                tries=saved.get('sdkTries',0) if same_package else 0
                if tries>=2:
                    continue
                verified=bool(app.get('publisherMetadataMatched') or
                              app['package'] in (row.get('publisherMetadata') or {}).get('packages',[]))
                due.append((not verified,order!=0,tries,size,row,app,asset))
    spent=finished=attempts=0
    for _,_,tries,size,row,app,asset in sorted(due,key=lambda item:item[:4]):
        if attempts>=max_apps:break
        if spent+size>max_bytes:continue
        api.check()
        attempts+=1
        spent+=size
        sha=asset['sha256']
        checks=row.setdefault('permissionChecks',{})
        if len(checks)>=60 and sha not in checks:
            checks.pop(next(iter(checks)))
        saved=checks.get(sha,{})
        result={'package':app['package'],'tries':saved.get('tries',0)+1,'sdkTries':tries+1}
        if saved.get('package')==app['package']:
            copy_manifest_fields(result,saved)
        try:
            with tempfile.TemporaryDirectory(prefix='corefetch-permissions-') as tmp:
                path=Path(tmp)/'release.apk'
                if api.download(asset['download'],path,size)!=sha:
                    raise ValueError('APK checksum mismatch')
                inspected=inspect('permissions',path)
                if inspected.get('package')!=app['package'] or any(inspected.get(k) for k in ('debuggable','split','testOnly')):
                    raise ValueError('APK identity mismatch')
                copy_manifest_fields(result,inspected)
                if 'manifestPermissions' in result or sdk_levels(result):
                    copy_manifest_fields(asset,result)
                    finished+=1
        except (OSError,ValueError,subprocess.TimeoutExpired):
            pass
        checks[sha]=result
    return finished


def refresh_review_context(api,rows,max_checks=12):
    due=[r for r in rows if rc.eligible_entries(r) and (r.get('reviewContext') or {}).get('key')!=rc.cache_key(r)]
    due.sort(key=lambda r:(bool(r.get('reviewContextAttempt')), -publisher_priority(r),
                           not any(e['evidence'].get('sourceBinding') for e in rc.eligible_entries(r)),
                           not bool(rc.description(r['repo'].get('description'))),r['repo']['name']))
    for row in due[:max_checks]:
        api.check()
        repo=row['repo']
        name=repo['name']
        row['reviewContextAttempt']=True
        try:
            docs=api.raw(raw_url(name,repo['branch'],'shizu_store.json'))
            sha=row.get('sourceSha')
            readme=''
            docs_feature={}
            if isinstance(sha,str) and re.fullmatch('[a-f0-9]{40}',sha):
                doc=api.raw(raw_url(name,sha,'README.md'))
                readme=rc.readme_excerpt(doc)
                targets={(e['package'],e.get('releaseTag')) for e in rc.eligible_entries(row)}
                if len(targets)==1 and (feature:=addon_feature(doc)):
                    package,tag=next(iter(targets))
                    if tag and tag==row.get('sourceRef'):
                        docs_feature={'tag':tag,'commit':sha,'package':package,'feature':feature}
            topic_values=repo.get('topics')
            if not isinstance(topic_values,list):
                info,_=api.get('/repos/'+name)
                topic_values=(info or {}).get('topics',[])
            row['reviewContext']={'key':rc.cache_key(row),
                'publisher':rc.matching_notes(docs,{e['package'] for e in rc.eligible_entries(row)}),
                'readme':readme,'readmeCommit':sha if readme else '', 'topics':rc.topics(topic_values),
                'secondaryFeature':docs_feature}
            row.pop('reviewContextAttempt',None)
        except (ValueError,OSError,TimeoutError):
            continue  # Keep scanning and retry context on a later round.


def review_card(row,entry,allow_rejected=False):
    """Presentation metadata for pending rows; no direct download is published."""
    repo=row['repo']
    package=entry.get('package')
    tag=entry.get('releaseTag')
    if not package or not tag:
        return None
    cache=row.get('reviewContext') or {}
    if cache.get('key')!=rc.cache_key(row):
        cache={}
    declared=cache.get('publisher',{}).get(package,{})
    card={'name':declared.get('name') or repo['name'].split('/')[-1].replace('-',' ').replace('_',' '),
          'package':package,'shortDescription':declared.get('shortDescription') or rc.clean(repo.get('description')),
          'version':tag[1:] if re.match(r'^[vV]\d',tag) else tag,
          'license':repo.get('license'), 'sourceType':source_kind(row.get('source') or {},package,repo.get('license'))}
    for key in ('icon','banner'):
        if artwork:=image(declared.get(key),repo['name'],repo['branch']):
            if key!="icon" or allow_rejected or not icon_source_bad(row,artwork):
                card[key]=artwork
    display=(row.get('displayRefresh') or {}).get(package,{})
    if display.get('key')==display_key(row,tag):
        for k,v in display.get('fields',{}).items():
            if k!='icon' or allow_rejected or not icon_source_bad(row,v):
                card[k]=v
    for marker in row.get('workMarker',[]):
        if len(marker)!=7 or marker[1]!=tag or marker[6]!=entry.get('asset'):
            continue
        b=(row.get('binaryCache') or {}).get(str(marker[2]),{})
        if b.get('package')!=package or b.get('error'):
            continue
        sha=b.get('sha256')
        card['apk']={'id':marker[2],'name':marker[6],'size':marker[5],'sha256':sha,'download':entry.get('download','')}
        card['versionName']=b.get('versionName')
        card['versionCode']=b.get('versionCode')
        check=(row.get('artworkChecks') or {}).get(sha,{})
        if art:=embedded_icon(b.get('embeddedIcon')) or embedded_icon(check.get('icon')):
            card['embeddedIcon']=art
        break
    return card


def review_report_row(row):
    repo=row['repo']
    cached=row.get('reviewContext') or {}
    if cached.get('key')!=rc.cache_key(row):
        cached={}
    submission=row.get('submission') or {}
    entries=[]
    for original in row.get('reviews',[]):
        entry=dict(original)
        evidence=entry.get('evidence',{})
        package=entry.get('package')
        if package and (evidence.get('dexCalls') or evidence.get('sourceCalls')):
            metadata=cached.get('publisher',{}).get(package,{})
            if card:=review_card(row,entry):
                entry['storeCard']=card
            entry['usageNotes']={'developer':metadata.get('developer',''),
                'publisherClosed':metadata.get('publisherClosed') is True,
                'community':rc.clean(submission.get('shizuku_usage')) if submission.get('package')==package else '',
                'description':rc.description(repo.get('description')),
                'readme':cached.get('readme',''), 'readmeCommit':cached.get('readmeCommit',''),
                'topics':rc.topics(cached.get('topics') if 'topics' in cached else repo.get('topics')),
                'sourceStatus':source_kind(row.get('source') or {},package,repo.get('license'))}
        if package in publisher_cache(row).get('packages',[]):
            entry['publisherMetadataMatched']=True
        cm.copy_count(entry,'githubStars',repo.get('githubStars'))
        entries.append(entry)
    return {'repository':repo['name'],'state':row.get('state'),'entries':entries,'error':row.get('error'),
            **({'releaseAvailability':row['releaseAvailability']} if row.get('releaseAvailability') else {}),
            **({'publisherStableNotice':publisher_cache(row).get('noticePackages',[])[:20],
                'publisherCards':publisher_cache(row).get('cards',{})}
               if row.get('releaseAvailability')=='prerelease_only' else {})}


def fdroid_overlap_rows(st):
    apps=[a for r in st['repos'].values() for a in r.get('apps',[])]
    pending=[]
    for r in st['repos'].values():
        for e in rc.eligible_entries(r):
            card=review_card(r,e) or {}
            pending.append({'package':e['package'],'name':card.get('name',''),'repository':r['repo']['name']})
    return apps,pending


def refresh_fdroid(st,source='fdroid'):
    """Publish last verified rows if the feed or the verification worker is unavailable."""
    old=st.get(source) or {}
    apps,pending=fdroid_overlap_rows(st)
    if source=='izzy' and (f:=st.get('fdroid',{})).get('rows'):
        from fdroid_sync import available
        apps.extend(available(f,apps,pending))
    try:
        with tempfile.TemporaryDirectory(prefix='corefetch-fdroid-') as d:
            request=Path(d)/'request.json'
            result=Path(d)/'result.json'
            request.write_text(json.dumps({'old':old,'base':apps+pending}),encoding='utf-8')
            subprocess.run([sys.executable,str(ROOT/'fdroid_sync.py'),'--input',str(request),'--result',str(result),'--source',source],
                           check=True,capture_output=True,text=True,timeout=240)
            refreshed=obj(result)
            if not isinstance(refreshed,dict) or refreshed.get('stats',{}).get('status')!='ok':
                raise ValueError('Invalid F-Droid result')
        st[source]=refreshed
    except (OSError,ValueError,subprocess.SubprocessError) as e:
        st[source]={**old,'stats':{**old.get('stats',{}),'status':'cached' if old.get('rows') else 'unavailable',
                      'error':type(e).__name__,'indexRead':False,'new':0,'apkDownloads':0}}
        print(source+' refresh skipped: '+type(e).__name__,file=sys.stderr)


def coverage_checkpoint(st,run):
    def window(track):
        pending=track.get('jobs') or []
        return {'completedThrough':track.get('completeThrough'),'remainingPartitions':len(pending),
                'next':{k:pending[0].get(k) for k in ('start','end','page')} if pending else None}
    docs=st.get('githubDocs') or {}
    tracks=docs.get('tracks') or {}
    return {'topicFullSweepCompletedThrough':st.get('fullDate'),
            'topicRecentCompletedThrough':st.get('discoveryDate'),
            'topicPartitionsRemaining':len(st.get('discovery',[])),
            'docsTracks':{k:window(tracks[k]) for k in ('readme','merged_pr') if k in tracks},
            'docsCandidateQueue':len(docs.get('queue',{})),
            'docSearchErrors':run.get('githubDocs',{}).get('errors',0),
            'knownCoverageWarnings':len(st.get('coverageWarnings',[]))}


def release_repo_hint(app):
    """Only expect a rename when all recorded GitHub APKs agree on the slug."""
    urls=[a.get('download','') for a in [app.get('apk') or {}, *(app.get('variants') or [])] if isinstance(a,dict)]
    candidates={}
    for url in filter(None,urls):
        if not isinstance(url,str):
            return None
        try:
            parsed=u.urlsplit(url)
        except ValueError:
            return None
        parts=parsed.path.split('/')
        if (parsed.scheme!='https' or parsed.netloc!='github.com' or parsed.query or parsed.fragment
                or len(parts)!=7 or parts[3:5]!=['releases','download']
                or not parts[5] or not parts[6].lower().endswith('.apk')):
            return None
        slug='/'.join(parts[1:3])
        if not REPO.fullmatch(slug) or parts[2] in ('.','..'):
            return None
        candidates[slug.casefold()]=slug
    return next(iter(candidates.values())) if len(candidates)==1 else None


def verified_repo_renames(api,st,limit=8):
    """Resolve via GitHub's immutable repository ID, never from an APK URL alone."""
    verified={}
    attempts=0
    for repo_id,row in st['repos'].items():
        for app in row.get('apps',[]):
            previous=app.get('repository')
            hint=release_repo_hint(app)
            if not (isinstance(previous,str) and REPO.fullmatch(previous) and hint
                    and hint.casefold()!=previous.casefold() and str(repo_id).isdigit()):
                continue
            key=(str(repo_id), previous.casefold(), hint.casefold())
            if key in verified:
                continue
            if attempts>=limit:
                return verified
            attempts+=1
            try:
                official,_=api.get('/repositories/'+str(repo_id))
            except Stop:
                return verified
            except (OSError,ValueError):
                continue
            if not isinstance(official,dict):
                continue
            name=official.get('full_name')
            if (str(official.get('id'))==str(repo_id) and official.get('private') is False
                    and isinstance(name,str) and name.casefold()==hint.casefold()):
                verified[key]=name
    return verified


def apply_repo_rename(app,repo_id,renames):
    previous=app['repository']
    hint=release_repo_hint(app)
    canonical=renames.get((str(repo_id),previous.casefold(),(hint or '').casefold()))
    if not canonical:
        return app
    result={**app,'repository':canonical}
    release=app.get('releaseUrl')
    prefix='https://github.com/'+previous+'/releases/tag/'
    if isinstance(release,str) and release.lower().startswith(prefix.lower()):
        result['releaseUrl']='https://github.com/'+canonical+'/releases/tag/'+release[len(prefix):]
    return result


def emit(st,out,run,repo_renames=None):
    out.mkdir(parents=True,exist_ok=True)
    groups={}
    for repo_id,r in st['repos'].items():
        for app in r.get('apps',[]):
            app=dict(app)
            cm.copy_count(app,'githubStars',r['repo'].get('githubStars'))
            public=apply_repo_rename(app,repo_id,repo_renames) if repo_renames else app
            groups.setdefault(app['package'],[]).append((app['repository'],public))
    # Hold the previous repository owner of a package when still present.
    selected=st.setdefault('selected',{})
    apps=[]
    duplicates=[]
    order={'open_source':0,'source_available':1,'source_unverified':2,'no_source_found':3}
    for package,group in sorted(groups.items()):
        group.sort(key=lambda a:(a[0]!=selected.get(package) and a[1]['repository']!=selected.get(package),order[a[1]['sourceType']],a[1]['repository'].lower()))
        old_name,primary=group[0]
        apps.append(primary)
        selected[package]=old_name
        if len(group)>1:
            duplicates.append({'package':package,'primary':primary['repository'],'otherRepositories':[a['repository'] for _,a in group[1:]]})
    source_data={}
    source_stats={}
    signed_options={}
    for source in ('fdroid','izzy'):
        data=st.get(source) or {}
        rows=[]
        if data.get('rows'):
            from fdroid_sync import available
            _,distribution_pending=fdroid_overlap_rows(st)
            rows=available(data,apps,distribution_pending,source)
            signed_options[source]=available(data,[],[],source)
            apps.extend(rows)
        source_data[source]=data
        source_stats[source]={**data.get('stats',{}),'active':len(rows)}
    apps=distribution_choices(apps,signed_options)
    fdroid_stats,izzy_stats=source_stats['fdroid'],source_stats['izzy']
    visible_pending={}
    known={a['package'] for a in apps}
    for row in st['repos'].values():
        for e in rc.eligible_entries(row):
            p=e['package']
            if p in known:
                continue
            card=review_card(row,e) or {}
            exists=bool(web_art(card.get('icon')) or embedded_icon(card.get('embeddedIcon')))
            visible_pending[p]=visible_pending.get(p,False) or exists
    counts={k:sum(a['sourceType']==k for a in apps) for k in order}
    stats={**run,'knownRepositories':len(st['repos']),'totalApps':len(apps),'sourceTypes':counts,
           'roles':{k:sum(a['shizukuRole']==k for a in apps) for k in ['mandatory','optional','secondary']},
           'bootstrapComplete':bool(st.get('fullDate')) and all(r['last'] for r in st['repos'].values()),
           'discoveryPending':len(st['discovery']),'unscanned':sum(not r['last'] for r in st['repos'].values()),
           'artworkAvailable':sum(bool((not a.get('iconSourceRejected') and web_art(a.get('icon'))) or embedded_icon(a.get('embeddedIcon'))) for a in apps),
           'pendingArtworkTracked':len(visible_pending),'pendingArtworkAvailable':sum(visible_pending.values()),
           'publisherClassified':sum(a.get('roleSource')=='publisher' for a in apps),
           'reviewEntries':sum(len(r.get('reviews',[])) for r in st['repos'].values()),
           'verifiedGitHubAPKs':sum(a.get('apk',{}).get('signatureStatus')=='verified' for a in apps if not a.get('distribution')),
           'pendingVerifiedDownloads':len({e.get('package') for r in st['repos'].values() for e in r.get('reviews',[])
                if e.get('package') not in known and e.get('verifiedApk')}),
           'betaVerifiedBuilds':sum((r.get('betaReleaseRecord') or {}).get('status')=='verified' for r in st['repos'].values()),
           'separateSignedSources':sum(bool(a.get('otherDistributions')) for a in apps),
           'coverageWarnings':st['coverageWarnings'],'coverage':coverage_checkpoint(st,run),'fdroid':fdroid_stats,'izzy':izzy_stats}
    st['history']=(st['history']+[stats])[-150:]
    from provider_scan import public_records, download_holds
    save(out/'catalog.json',{'schemaVersion':1,'generatedAt':run['at'],'apps':apps,
                             'verifiedProviders':public_records(st.get('providerScan') or {}),
                             'providerDownloadHolds':download_holds(st.get('providerScan') or {})})
    save(out/'open-source.json',[a for a in apps if a['sourceType']=='open_source'])
    save(out/'no-source-found.json',[a for a in apps if a['sourceType']=='no_source_found'])
    save(out/'source-unverified.json',[a for a in apps if a['sourceType'] in ('source_unverified','source_available')])
    save(out/'report.json',stats)
    save(out/'runs.json',st['history'])
    for source,data in source_data.items():
        save(out/(source+'-review.json'),{'snapshot':data.get('timestamp'),'stats':source_stats[source],'candidates':data.get('review',[])})
    beta_records=[]
    stable_signers={(a['package'],a.get('repository')):verified_signers(a.get('apk')) for a in apps}
    for row in st['repos'].values():
        beta=row.get('betaReleaseRecord') or {}
        v=beta.get('lastGood')
        if beta.get('status')!='verified' or not isinstance(v,dict):continue
        known=stable_signers.get((v['package'],v['repository']))
        if known and known!=verified_signers(v.get('apk')):continue
        publisher=publisher_cache(row)
        matched=v['package'] in publisher.get('packages',[])
        card=publisher.get('cards',{}).get(v['package'],{}) if matched else {}
        v=dict(v)
        cm.copy_count(v,'githubStars',row['repo'].get('githubStars'))
        beta_records.append({**v,**card,
                            'publisherMetadataMatched':matched,
                            'awaitingStable':row.get('releaseAvailability')=='prerelease_only'})
    save(out/'review.json',{'repositories':[review_report_row(r) for r in st['repos'].values()
                         if r.get('reviews') or r.get('error') or r.get('releaseAvailability')=='prerelease_only'],
                         'duplicates':duplicates,'providerLeads':list((st.get('providerScan') or {}).get('forkLeads',{}).values()),
                         'betaBuilds':beta_records[:100]})
    summary=(
        f"# Shizuku catalog\n\n- Run: {run['at']}\n- Known repositories: {stats['knownRepositories']}\n"
        f"- New repositories: {stats['newRepositories']} · New apps: {stats['newApps']} · Checked: {stats['checked']}\n"
        f"- Total apps: {len(apps)} · Open source: {counts['open_source']} · No public source found: {counts['no_source_found']}\n"
        f"- Public source/licence not confirmed: {counts['source_available']+counts['source_unverified']}\n"
        f"- App icons available: {stats['artworkAvailable']} / {len(apps)} · Main repaired: {run.get('iconsRecovered',0)} · Pending repaired: {run.get('pendingIconsRecovered',0)}\n"
        f"- Pending artwork: {stats['pendingArtworkAvailable']} / {stats['pendingArtworkTracked']}\n"
        f"- F-Droid: {fdroid_stats.get('status','disabled')} · Active: {fdroid_stats['active']} · Newly admitted: {fdroid_stats.get('new',0)} · APK downloads: {fdroid_stats.get('apkDownloads',0)}\n"
        f"- IzzyOnDroid: {izzy_stats.get('status','disabled')} · Active: {izzy_stats['active']} · Newly admitted: {izzy_stats.get('new',0)} · APK downloads: {izzy_stats.get('apkDownloads',0)}\n"
        f"- GitHub docs discovery: {run.get('githubDocs',{}).get('status','disabled')} · Queued matches: {run.get('githubDocs',{}).get('candidates',0)} · Repositories given to scanner: {run.get('githubDocs',{}).get('enrolled',0)} · Waiting: {run.get('githubDocs',{}).get('queue',0)}\n"
        f"- Verified pending APKs: {stats['pendingVerifiedDownloads']} · Beta builds tracked: {stats['betaVerifiedBuilds']} (separate)\n"
        f"- Provider APKs: {run.get('providerScan',{}).get('verifiedAvailable',0)} verified · {run.get('providerScan',{}).get('forksToReview',0)} new fork leads\n"
        f"- Publisher intake: {run.get('publisherIntake',{}).get('checked',0)} root files checked · {run.get('publisherPrioritySelected',0)} priority repositories scanned\n"
        f"- Display metadata refreshed: {run.get('displayRefreshed',0)}\n"
        f"- Roles: {stats['roles']}\n- Initial discovery/first-pass complete: {stats['bootstrapComplete']}\n"
        f"- Unscanned: {stats['unscanned']} · Review entries: {stats['reviewEntries']} · REST requests: {run['apiRequests']}\n"
        f"- Status: {run['status']}\n\nDownload the run artifact to open `index.html` or inspect the JSON files.\n"
    )
    (out/'summary.md').write_text(summary)
    if p:=os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(p,'a') as f: f.write(summary)
    from report_page import render
    render(out,stats,apps)
    print(summary)

def main():
    pa=argparse.ArgumentParser(description=__doc__)
    pa.add_argument('--workspace',type=Path,default=Path('local-data'))
    pa.add_argument('--max-requests',type=int,default=780)
    pa.add_argument('--max-repos',type=int,default=500)
    pa.add_argument('--max-assets-per-repo',type=int,default=6)
    pa.add_argument('--minutes',type=int,default=40)
    pa.add_argument('--fdroid',action='store_true',help='Refresh signed F-Droid feed before generating the catalog')
    pa.add_argument('--izzy',action='store_true',help='Refresh signed IzzyOnDroid feed before generating the catalog')
    pa.add_argument('--beta-and-pending-downloads',action='store_true',help='Verify beta APKs and incrementally verify existing pending APKs')
    pa.add_argument('--provider-scan',action='store_true',help='Refresh independently verified APKs for Shizuku service providers')
    pa.add_argument('--docs-discovery',action='store_true',help='Use README and merged GitHub PR titles as discovery hints')
    args=pa.parse_args()
    if os.environ.get("COREFETCH_REQUIRE_APK_SIGNATURE")=="1" and not signer_command():
        pa.error("Android apksigner is required for this scan")
    root=args.workspace
    state=root/'state.json'
    st=obj(state,randata())
    api=Github(os.environ.get('GH_TOKEN',''),args.max_requests,time.monotonic()+60*args.minutes)
    now=dt.datetime.now(dt.timezone.utc)
    stamp=int(now.timestamp())
    initial_repos=set(st['repos'])
    initial_apps={p['package'] for r in st['repos'].values() for p in r.get('apps',[])}
    run={'at':now.isoformat(),'checked':0,'results':{},'status':'completed'}
    repo_renames=verified_repo_renames(api,st)
    try:
        seeds(api,st)
        discover(api,st,date(now))
        if args.docs_discovery:
            from github_discovery import run as discover_docs
            run['githubDocs']=discover_docs(api,st,date(now),register,soft_error=(OSError,ValueError,Stop))
        if args.provider_scan:
            from provider_scan import refresh as refresh_providers
            run['providerScan']=refresh_providers(api,st.setdefault('providerScan',{}),stamp,inspect,
                                                   soft_error=(OSError,ValueError,subprocess.TimeoutExpired))
        run['publisherIntake']=prime_publisher_metadata(api,st['repos'].values(),stamp)
        refresh_review_context(api,st['repos'].values())
        run['catalogStatsChecked']=cm.refresh(api,st['repos'].values(),stamp)
        source_due=[r for r in st['repos'].values() if needs_source_refresh(r)]
        dex_due=[r for r in st['repos'].values() if obsolete_dex_keys(r)]
        def migration_batch(rows,limit):
            rows.sort(key=lambda r:(not r.get('migrationAttempted'),
                                    bool(obsolete_dex_keys(r)),r['repo'].get('created','')),reverse=True)
            return rows[:limit]
        source_batch={id(r):r for r in migration_batch(source_due,12)}
        dex_batch={id(r):r for r in migration_batch(dex_due,8)}
        role_due=[r for r in st['repos'].values() if needs_role_metadata(r)]
        role_due.sort(key=lambda r:(-publisher_priority(r),not bool(release_scope(r)),
                                     not any(a.get('roleSource')=='publisher' for a in r.get('apps',[])),
                                     not any(e.get('evidence',{}).get('dexCallBasis') for e in r.get('reviews',[])),
                                     r['last'],r['repo']['name']))
        publisher_batch={id(r):r for r in role_due[:16]}
        pending_batch={}
        beta_batch={}
        beta_budget=None
        if args.beta_and_pending_downloads:
            p_rows=[r for r in st['repos'].values() if unsigned_pending_key(r) is not None
                    and stamp-r.get('pendingSignatureProbe',0)>=5400]
            p_rows.sort(key=lambda r:(r.get('pendingSignatureProbe',0),-publisher_priority(r),r['repo']['name']))
            pending_batch={id(r):r for r in p_rows[:6]}
            beta_batch={id(r):r for r in beta_priority(st['repos'].values(),stamp)}
            beta_budget={'downloads':0,'maxDownloads':8,'newVerified':0,'errors':0}
            run['betaScan']=beta_budget
        refresh={**pending_batch,**beta_batch,**source_batch,**dex_batch,**publisher_batch}
        waiting={id(r) for r in source_due+dex_due}
        def due_age(row):
            if row.get('docDiscoveryOnly') and not row.get('apps') and not row.get('retry'):
                return 86400
            return 5400
        due=[r for r in st['repos'].values() if (not r['last'] or stamp-r['last']>=due_age(r)) and id(r) not in waiting and id(r) not in publisher_batch]
        due.sort(key=lambda r:(bool(r['last']),0 if r['last'] or r['repo']['license'] in OPEN_LICENSES else 1,r['last'],r['repo']['name']))
        run['publisherPrioritySelected']=0
        head=list(refresh.values())[:args.max_repos]
        tail=reserve_publisher_slots(due,args.max_repos-len(head))
        for row in head+tail:
            api.check()
            row.pop('error',None)
            try:
                if id(row) in source_batch or id(row) in dex_batch:
                    row['migrationAttempted']=True
                if id(row) in pending_batch:row['pendingSignatureProbe']=stamp
                result=check_repo(api,row,args.max_assets_per_repo,stamp,
                                  refresh_source=id(row) in source_batch,refresh_dex=id(row) in dex_batch,
                                  refresh_publisher=id(row) in publisher_batch,
                                  refresh_pending=id(row) in pending_batch,refresh_beta=id(row) in beta_batch,
                                  beta_budget=beta_budget)
            except (ValueError,OSError,subprocess.TimeoutExpired) as e:
                row['error']=str(e)[:180]
                result='error'
            row['last']=stamp
            run['publisherPrioritySelected']+=int(publisher_priority(row)>0)
            run['checked']+=1
            run['results'][result]=run['results'].get(result,0)+1
            if run['checked']%20==0:
                save(state,st)
        run['publisherBetaIntake']=prime_publisher_metadata(api,
            (r for r in st['repos'].values() if r.get('releaseAvailability')=='prerelease_only'),stamp,max_checks=8)
        run['displayRefreshed']=refresh_cached_display(api,st['repos'].values())
        refresh_icon_sources(api,st['repos'].values(),stamp)
        run['permissionsBackfilled']=refresh_manifest_permissions(api,st['repos'].values())
        run['iconsRecovered']=refresh_missing_artwork(api,st['repos'].values(),max_apps=8,max_bytes=120*1024**2)
        run['pendingIconsRecovered']=refresh_missing_artwork(api,st['repos'].values(),max_apps=10,max_bytes=120*1024**2,for_review=True)
        refresh_publisher_badges(api,st['repos'].values())
    except Stop as e:
        run['status']=str(e)
    except Exception as e:
        run['status']='Run stopped: '+type(e).__name__
        print(str(e)[:220],file=sys.stderr)
    finally:
        run['apiRequests']=api.calls
        run['newRepositories']=len(set(st['repos'])-initial_repos)
        run['newApps']=len({p['package'] for r in st['repos'].values() for p in r.get('apps',[])}-initial_apps)
        if args.fdroid:
            refresh_fdroid(st)
        if args.izzy:
            refresh_fdroid(st,'izzy')
        emit(st,root/'output',run,repo_renames)
        save(state,st)
    return 2 if run['status'].startswith('Run stopped') else 0

if __name__=='__main__':
    sys.exit(main())
