"""F-Droid signed index, discovery and static verification for CoreFetch."""
import argparse, base64, concurrent.futures, csv, hashlib, json, re, subprocess, tempfile
from pathlib import Path
from apk_signatures import collect_signers
from manifest_permissions import copy_manifest_fields, sanitize, sdk_levels
from datetime import datetime, timezone
from io import BytesIO
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from zipfile import ZipFile

BASE = 'https://f-droid.org/repo'
IZZY_BASE = 'https://apt.izzysoft.de/fdroid/repo'
IZZY_PIN = '3bf0d6abfeae2f401707b6d966be743bf0eee49c2561b9ba39073711f628937a'
PIN = '43238d512c1e5eb2d6569f4a3afbf5523418b82e0a3ed1552770abb9a9c9ccab'
PERMS = {'moe.shizuku.manager.permission.API', 'moe.shizuku.manager.permission.API_V23'}
HEX = re.compile('[0-9a-f]{64}')
PK = re.compile(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+')
ROLES = {'mandatory','optional','secondary'}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kw):
        return None

def fetch(url, limit, source_base=BASE):
    if source_base not in (BASE,IZZY_BASE) or not url.startswith(source_base+'/') or urlsplit(url).netloc!=urlsplit(source_base).netloc:
        raise ValueError('Unexpected source URL')
    from urllib.error import HTTPError, URLError
    for attempt in range(2):
        try:
            with build_opener(NoRedirect()).open(Request(url,headers={'User-Agent':'CoreFetch/1.0 F-Droid'}),timeout=18) as r:
                data=r.read(limit+1)
            if len(data)>limit:
                raise ValueError('Response exceeds byte limit')
            return data
        except HTTPError as err:
            if attempt or err.code not in (408,429,500,502,503,504):raise
        except (TimeoutError,URLError):
            if attempt:raise

def sha(b): return hashlib.sha256(b).hexdigest()
def b64sha(b): return base64.b64encode(hashlib.sha256(b).digest())

def signed_entry(jar, pin=PIN, alias='CIARANG'):
    if (pin,alias) not in ((PIN,'CIARANG'),(IZZY_PIN,'NEBO')): raise ValueError('Unknown repository signing key')
    if len(jar)>128_000: raise ValueError('Oversized F-Droid entry')
    with ZipFile(BytesIO(jar)) as z:
        names=['entry.json',f'META-INF/{alias}.SF',f'META-INF/{alias}.RSA','META-INF/MANIFEST.MF']
        if any(z.namelist().count(n)!=1 or z.getinfo(n).file_size>64_000 for n in names):
            raise ValueError('Invalid entry members')
        entry,sf,rsa,mf=(z.read(n) for n in names)
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)
        (p/'sf').write_bytes(sf); (p/'rsa').write_bytes(rsa)
        subprocess.run(['openssl','cms','-verify','-binary','-inform','DER','-in',str(p/'rsa'),'-content',str(p/'sf'),'-noverify','-signer',str(p/'signer'),'-out',str(p/'content')],check=True,capture_output=True,timeout=15)
        pem=(p/'signer').read_bytes()
    if pem.count(b'BEGIN CERTIFICATE')!=1 or sha(base64.b64decode(b''.join(pem.splitlines()[1:-1]),validate=True))!=pin:
        raise ValueError('F-Droid repository signer changed')
    m=re.search(rb'(?m)^SHA-256-Digest-Manifest: ([^\r\n]+)',sf)
    n=re.search(rb'(?m)^Name: entry\.json\r?\nSHA-256-Digest: ([^\r\n]+)',mf)
    if not m or not n or m[1]!=b64sha(mf) or n[1]!=b64sha(entry):
        raise ValueError('F-Droid entry digest mismatch')
    d=json.loads(entry); i=d['index']
    if i['name']!='/index-v2.json' or not HEX.fullmatch(i['sha256']) or not 0<i['size']<=120_000_000:
        raise ValueError('Unexpected index metadata')
    return d

def load_index(entry, data):
    i=entry['index']
    if len(data)!=i['size'] or sha(data)!=i['sha256']:
        raise ValueError('Index checksum does not match signed entry')
    d=json.loads(data)
    if d['repo']['timestamp']!=entry['timestamp'] or len(d['packages'])!=i['numPackages']:
        raise ValueError('Index snapshot does not match signed entry')
    return d['packages']

def choose(pkg,p):
    vs=[v for v in p.get('versions',{}).values() if type(v.get('manifest',{}).get('versionCode')) is int]
    if not vs: return None
    maxv=max(v['manifest']['versionCode'] for v in vs)
    preferred=p['metadata'].get('preferredSigner')
    for v in sorted((v for v in vs if v['manifest']['versionCode']==maxv),key=lambda a:(preferred not in a['manifest'].get('signer',{}).get('sha256',[]),'nativecode' in a['manifest'],a.get('file',{}).get('name',''))):
        m=v['manifest']; f=v.get('file',{}); sign=m.get('signer',{}).get('sha256',[])
        perms={x.get('name') for field in ('usesPermission','usesPermissionSdk23') for x in m.get(field,[])}
        if not (perms & PERMS and len(sign)==1 and HEX.fullmatch(sign[0]) and re.fullmatch('/'+re.escape(pkg)+r'_[0-9]+\.apk',f.get('name','')) and HEX.fullmatch(f.get('sha256','')) and type(f.get('size')) is int and 0<f['size']<160*1024*1024):
            continue
        return v
    return None

def local(s):
    return s.get('en-US') or s.get('en') or next(iter(s.values()),'') if isinstance(s,dict) else ''

def repo(s):
    if not isinstance(s,str):return ''
    try:u=urlsplit(s if '://' in s else 'https://github.com/'+s)
    except ValueError:return ''
    if not u.hostname or u.username or u.password: return ''
    path=u.path.strip('/').lower().removesuffix('.git')
    if u.hostname.lower() in ('github.com','codeberg.org'):
        path='/'.join(path.split('/')[:2]).removesuffix('.git')
    return u.hostname.lower()+'/'+path if path else ''

def label(s):
    return re.sub('[^a-z0-9]+','',s.casefold())

def conflicts(c,apps):
    pkg,n,r=c['package'],label(c['name']),repo(c['source'])
    hits=[]
    for a in apps:
        other=a.get('package',''); name=label(a.get('name',''))
        if (pkg==other or (r and r==repo(a.get('repository',''))) or (len(n)>3 and n==name)
            or pkg.lower().startswith(other.lower()+'.') or other.lower().startswith(pkg.lower()+'.')):
            hits.append(other)
    return sorted(set(hits))

def artwork_url(pkg,name,source_base=BASE):
    icon_name=r'icon(?:_[A-Za-z0-9_=-]+)?' if source_base==IZZY_BASE else r'icon_[A-Za-z0-9_=-]+'
    pattern=r'/'+re.escape(pkg)+r'/[A-Za-z0-9-]+/'+icon_name+r'\.(?:png|webp|jpg|jpeg)'
    return source_base+name if isinstance(name,str) and re.fullmatch(pattern,name) else ''

def indexed_permissions(manifest):
    data=[]
    for field,min_sdk in (('usesPermission',0),('usesPermissionSdk23',23)):
        items=manifest.get(field,[])
        if not isinstance(items,list):return None
        for item in items:
            if not isinstance(item,dict):return None
            data.append({'name':item.get('name'),'minSdk':min_sdk,'maxSdk':item.get('maxSdkVersion',0)})
    # No fields is not proof that the store collected an empty list.
    return sanitize(data) if 'usesPermission' in manifest or 'usesPermissionSdk23' in manifest else None


def extract(packages,previous=None,source_base=BASE):
    out={}
    previous=previous or {}
    for pkg,p in packages.items():
        if not PK.fullmatch(pkg):continue
        v=choose(pkg,p)
        if not v:continue
        m=p['metadata']; f=v['file']; manifest=v['manifest']
        art=local(m.get('icon')); art=art if isinstance(art,dict) else {}
        stamp=v.get('added',m.get('lastUpdated'))
        out[pkg]={'package':pkg,'name':str(local(m.get('name')) or pkg)[:120],'source':m.get('sourceCode','') or '',
          'short':str(local(m.get('summary')) or '')[:200],'license':m.get('license','NOASSERTION'),
          'versionCode':manifest['versionCode'],'version':str(manifest.get('versionName') or manifest['versionCode'])[:120],
          'signer':manifest['signer']['sha256'][0],'apkPath':f['name'],'sha256':f['sha256'],'size':f['size'],
          'icon':artwork_url(pkg,art.get('name'),source_base),'iconSHA':art.get('sha256'),'iconSize':art.get('size'),
          'publishedAt':datetime.fromtimestamp(stamp/1000,timezone.utc).isoformat() if type(stamp) is int and 0<stamp<4_000_000_000_000 else None}
        uses_sdk=manifest.get('usesSdk')
        copy_manifest_fields(out[pkg],{'manifestPermissions':indexed_permissions(manifest),
                                       **sdk_levels(uses_sdk if isinstance(uses_sdk,dict) else {})})
        old=previous.get(pkg)
        if old and any(v0.get('file',{}).get('sha256')==old and
                       v0.get('manifest',{}).get('signer',{}).get('sha256')==[out[pkg]['signer']]
                       for v0 in p['versions'].values()):
            out[pkg]['oldApkStillPresent']=old
    return out

def static_check(c,data,tools):
    if len(data)!=c['size'] or sha(data)!=c['sha256']:raise ValueError('APK checksum mismatch')
    if not tools:raise ValueError('APK tools required for a changed build')
    signer,aapt=tools
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/'download.apk';p.write_bytes(data)
        sig=subprocess.run(['java','-jar',str(signer),'verify','--print-certs',str(p)],check=True,capture_output=True,text=True,timeout=60).stdout
        if collect_signers(sig)!=[c['signer']]:
            raise ValueError('APK signing certificate mismatch')
        out=subprocess.run([str(aapt),'dump','badging',str(p)],check=True,capture_output=True,text=True,timeout=60).stdout
        m=re.search(r"(?m)^package: name='([^']+)' versionCode='([^']+)'",out)
        if not m or m.groups()!=(c['package'],str(c['versionCode'])) or not re.search(r"uses-permission[^\n]*moe\.shizuku\.manager\.permission\.API(?:_V23)?'",out):
            raise ValueError('APK package, version or Shizuku permission mismatch')

def same_project_alternate(c,base):
    upstream=repo(c['source'])
    if not upstream.startswith('github.com/'):
        return False
    matches=[a for a in base if conflicts(c,[a])]
    return bool(matches) and all(a.get('package')==c['package'] and repo(a.get('repository',''))==upstream for a in matches)


def review(candidates,approved,base,old,tools=None,download=fetch,budget=8,attempts=None,source_base=BASE,excluded=None,keep_same_project=False):
    accepted=[]; queue=[]; cache={}; downloads=0
    attempts=attempts or {}
    excluded=excluded or {}
    for pkg,c in sorted(candidates.items(),key=lambda row:(attempts.get(row[0],0),row[0])):
        if pkg in excluded:
            queue.append(dict(package=pkg,status=excluded[pkg]['reason'],upstreamPackage=excluded[pkg]['upstreamPackage']));continue
        seed=approved.get(pkg); hit=conflicts(c,base)
        if hit and not (seed and keep_same_project and same_project_alternate(c,base)):
            queue.append(dict(package=pkg,status='existing_or_variant',matches=hit));continue
        if not seed:
            queue.append(dict(package=pkg,status='new_needs_role_review'));continue
        if c['sha256']!=seed['sha256'] and re.search(r'(?i)(?:^|[. _+-])(?:alpha|beta|rc|nightly|snapshot|preview|debug)(?:[0-9.]|$|[ _+-])',c['version']):
            queue.append(dict(package=pkg,status='prerelease_not_admitted'));continue
        if c['signer']!=seed['signer_sha256']:
            queue.append(dict(package=pkg,status='signer_changed'));continue
        cv=c['versionCode']; sv=int(seed['versionCode']); h=c['sha256']
        prior=old.get(pkg,{})
        verified_cv=prior.get('versionCode',sv)
        if cv<max(sv,verified_cv):
            queue.append(dict(package=pkg,status='version_rollback'));continue
        if (cv==sv and h!=seed['sha256']) or (cv==verified_cv and prior.get('sha256',h)!=h):
            queue.append(dict(package=pkg,status='same_version_apk_replaced'));continue
        if h==seed['sha256'] and cv==sv or prior.get('sha256')==h and cv==verified_cv:
            cache[pkg]={'sha256':h,'versionCode':cv}
        elif tools and downloads<budget:
            downloads+=1
            try:
                static_check(c,download(source_base+c['apkPath'],c['size']),tools)
                cache[pkg]={'sha256':h,'versionCode':cv}
            except (ValueError,OSError,subprocess.SubprocessError) as err:
                queue.append(dict(package=pkg,status='apk_check_failed',reason=type(err).__name__));continue
        else:
            queue.append(dict(package=pkg,status='changed_awaiting_apk_check'));continue
        accepted.append((c,seed))
    for pkg in sorted(approved.keys()-candidates.keys()):
        queue.append(dict(package=pkg,status='not_in_signed_index_or_permission_removed'))
    return accepted,queue,downloads,cache

def icon(c, cache_dir, download=fetch):
    if not c['icon'] or not HEX.fullmatch(str(c['iconSHA'])) or type(c['iconSize']) is not int or not 0<c['iconSize']<1_000_000:
        return ''
    path=cache_dir/c['iconSHA']
    try:
        b=path.read_bytes() if path.is_file() else download(c['icon'],c['iconSize'])
        if len(b)!=c['iconSize'] or sha(b)!=c['iconSHA']:return ''
        t='png' if b.startswith(b'\x89PNG\r\n\x1a\n') else 'webp' if b.startswith(b'RIFF') and b[8:12]==b'WEBP' else 'jpeg' if b.startswith(b'\xff\xd8\xff') else ''
        if not t:return ''
        if not path.is_file():path.write_bytes(b)
        return 'data:image/'+t+';base64,'+base64.b64encode(b).decode()
    except (OSError,ValueError):return ''

def row(c,s,art):
    repo_id=repo(c['source'])
    result={'package':c['package'],'name':c['name'],'repository':repo_id.split('/',1)[1] if repo_id.startswith('github.com/') else '',
        'distribution':'fdroid','sourceType':'source_unverified','license':c['license'],'shizukuRole':s['role_hint'],
        'shortDescription':c['short'],'longDescription':c['short'],'versionName':c['version'],'versionCode':c['versionCode'],
        'publishedAt':c['publishedAt'],'releaseTag':'fdroid:'+str(c['versionCode']),'releaseUrl':'https://f-droid.org/packages/'+c['package']+'/',
        'apk':{'download':BASE+c['apkPath'],'name':c['apkPath'][1:],'size':c['size']},'embeddedIcon':art,'variants':[]}
    copy_manifest_fields(result['apk'],c)
    return result

