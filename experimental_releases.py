"""Separate, bounded verification for publisher beta releases. Never admits stable apps."""
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import unquote,urlsplit

from catalog_metrics import copy_count
from manifest_permissions import copy_manifest_fields
from apk_signatures import verify_signers,signing_fields,verified_signers

APK_LIMIT=48*1024**2
BETA=re.compile(r'(?:^|[. _+-])(?:alpha|beta|rc|preview)(?:[0-9]|[. _+-]|$)',re.I)
REJECT=re.compile(r'(?:^|[. _+-])(?:debug|unsigned|dev|test|androidtest|split|nightly|snapshot|drop[-_.]?in|compat[-_.]?hub)(?:[. _+-]|$)',re.I)
TAG=re.compile(r'[A-Za-z0-9][A-Za-z0-9._+()/-]{0,160}')
ASSET=re.compile(r'[A-Za-z0-9][A-Za-z0-9._+()-]{0,174}\.apk',re.I)

def exact_github(url,repo,path):
    if not isinstance(url,str) or not isinstance(repo,str) or any(ord(c)<33 or c=='\\' for c in url):
        return False
    try:p=urlsplit(url)
    except ValueError:return False
    base='/'+repo+'/'
    got=unquote(p.path)
    return (p.scheme=='https' and p.netloc.lower()=='github.com' and not p.query and not p.fragment
            and got[:len(base)].casefold()==base.casefold() and got[len(base):]==path)

def safe_tag(t):
    return isinstance(t,str) and TAG.fullmatch(t) and all(x not in ('','.','..') for x in t.split('/'))

def release_assets(releases,repo):
    for r in releases if isinstance(releases,list) else []:
        if not isinstance(r,dict):continue
        t=r.get('tag_name')
        if not safe_tag(t) or r.get('draft') or not (r.get('prerelease') is True or BETA.search(t)):
            continue
        if not exact_github(r.get('html_url'),repo,'releases/tag/'+t):
            continue
        options=[]
        for a in r.get('assets',[]):
            n=a.get('name','')
            if (not isinstance(n,str) or not ASSET.fullmatch(n) or REJECT.search(n) or a.get('state')!='uploaded'
                or type(a.get('size')) is not int or not 0<a['size']<=APK_LIMIT
                or not exact_github(a.get('browser_download_url'),repo,'releases/download/'+t+'/'+n)):
                continue
            options.append(a)
        if options:
            return r,sorted(options,key=lambda a:(not bool(re.search(r'universal|all|release',a['name'],re.I)),a['name'].casefold()))[0]
    return None,None


def signed_release_asset(repo,tag,apk,beta=False):
    """Treat report/pub projection as untrusted. Match channel, release and certs."""
    if not isinstance(apk,dict) or not safe_tag(tag):
        return {}
    name=apk.get('name'); size=apk.get('size')
    if (not isinstance(name,str) or not ASSET.fullmatch(name) or REJECT.search(name) or
        (not beta and (BETA.search(name) or BETA.search(tag))) or type(size) is not int
        or not 0<size<=(APK_LIMIT if beta else 350*1024**2)
        or not exact_github(apk.get('download'),repo,'releases/download/'+tag+'/'+name)):
        return {}
    certs=verified_signers(apk)
    if not certs:return {}
    out={'name':name,'size':size,'download':apk['download'],
         'signatureStatus':'verified','signerSha256Set':list(certs)}
    copy_count(out,'downloadCount',apk.get('downloadCount'))
    copy_manifest_fields(out,apk)
    return out


def stable_review_file(repo,tag,a,b):
    if not verified_signers(b):return {}
    out=signed_release_asset(repo,tag,{'name':a['name'],'download':a['browser_download_url'],
           'size':a['size'],'signatureStatus':b.get('signatureStatus'),'signerSha256Set':b.get('signerSha256Set')})
    if out:
        copy_count(out,'downloadCount',a.get('download_count'))
        copy_manifest_fields(out,b)
    return out


def inspect_beta(api,repo,r,a,inspect,role,proven_usage,stable_rows,previous):
    with tempfile.TemporaryDirectory(prefix='corefetch-beta-') as d:
        p=Path(d)/'candidate.apk'
        h=api.download(a['browser_download_url'],p,APK_LIMIT)
        expected=a.get('digest')
        if p.stat().st_size!=a['size'] or isinstance(expected,str) and expected.startswith('sha256:') and h!=expected[7:].lower():
            return 'asset_mismatch',None
        sig=verify_signers(p)
        if sig['status']!='verified':
            return ('pending_signature' if sig['status']=='unavailable' else 'invalid_signature'),None
        b=inspect('apk',p)
    if any(b.get(k) for k in ('debuggable','split','testOnly')):
        return 'wrong_build',None
    package=b.get('package')
    if not package:return 'no_package',None
    classification,evidence=role({},b,{})
    if classification=='no_signal' or not proven_usage(evidence):
        return 'usage_not_confirmed',None
    related=[v for v in stable_rows if v.get('package')==package]
    if previous and previous.get('package')==package:related.append(previous)
    found=tuple(sig['signerSha256Set'])
    if any(c and c!=found for v in related if (c:=verified_signers(v.get('apk')))):
        return 'signer_changed',None
    apk=signed_release_asset(repo['name'],r['tag_name'],{'name':a['name'],'download':a['browser_download_url'],
                            'size':a['size'],**signing_fields(sig)},beta=True)
    copy_manifest_fields(apk,b)
    return 'verified',{'name':next((v['name'] for v in stable_rows if v.get('package')==package and v.get('name')),repo['name'].split('/')[-1]),
        'package':package,'repository':repo['name'],'sourceType':'source_unverified',
        'betaRelease':True,'shizukuRole':'unclassified','releaseTag':r['tag_name'],
        'releaseUrl':r['html_url'],'versionName':b.get('versionName'),'versionCode':b.get('versionCode'),
        'publishedAt':r.get('published_at'),'shortDescription':repo.get('description','')[:280],
        'embeddedIcon':b.get('embeddedIcon'),'apk':apk}


def stage_beta(api,row,releases,budget,inspect,role,proven_usage):
    repo=row['repo']
    rel,a=release_assets(releases,repo['name'])
    if not a:
        if isinstance(existing:=row.get('betaReleaseRecord'),dict):
            existing['status']='no_candidate'
        return
    st=row.setdefault('betaReleaseRecord',{})
    marker=[rel.get('id'),rel['tag_name'],a.get('id'),a.get('updated_at'),a.get('digest'),a['size'],a['browser_download_url']]
    if st.get('marker')==marker and st.get('status') in ('verified','invalid_signature','signer_changed','usage_not_confirmed','wrong_build','no_package'):
        return
    previous=st.get('lastGood')
    if budget['downloads']>=budget['maxDownloads']:
        st.update(status='queued')
        return
    budget['downloads']+=1
    st.update(marker=marker,status='pending')
    try:
        status,rec=inspect_beta(api,repo,rel,a,inspect,role,proven_usage,row.get('apps',[]),previous)
    except (OSError,ValueError,TimeoutError,subprocess.TimeoutExpired):
        budget['errors']+=1
        return
    st['status']=status
    if rec:
        st['lastGood']=rec
        budget['newVerified']+=1


def beta_priority(rows,stamp,limit=8):
    def eligible(r):
        st=r.get('betaReleaseRecord') or {}
        return (st.get('status') in ('queued','pending','pending_signature','asset_mismatch') or
                (st.get('status')=='verified' and stamp-r.get('betaProbe',0)>=86400) or
                (r.get('releaseAvailability')=='prerelease_only' and not st) or
                (r.get('state')=='no_release_apk' and 'releaseAvailability' not in r))
    batch=[r for r in rows if eligible(r) and stamp-r.get('betaProbe',0)>=1800]
    batch.sort(key=lambda r:(r.get('betaProbe',0),r.get('releaseAvailability')!='prerelease_only',
                           not bool((r.get('publisherMetadata') or {}).get('packages')),r['repo']['name']))
    return batch[:limit]
