"""Bounded first-party scan for Shizuku service providers (not client apps)."""
from manifest_permissions import copy_manifest_fields
import re
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

from apk_signatures import VERIFIER_REV, verify_signers, verified_signers, signing_fields

UPSTREAM='RikkaApps/Shizuku'
PORTER='d4rken-org/porter'
PORTER_PACKAGE='eu.darken.porter'
PORTER_RC=re.compile(r'v[0-9]+(?:\.[0-9]+){2}-rc[0-9]+',re.I)
RC_POLICY_REV=1


def porter_rc_asset(repo,tag,name):
    return (repo.casefold()==PORTER.casefold() and isinstance(tag,str)
            and PORTER_RC.fullmatch(tag) and isinstance(name,str)
            and name==f'porter-{tag}-release.apk')
# These identity and edition constraints describe reviewed projects, not links
# to particular release files. The release, fingerprint and bytes come from GitHub.
PROJECTS=(
    (UPSTREAM,'moe.shizuku.privileged.api',r'shizuku-v[\w.()\-]+-release'),
    ('rushiranpise/Shizuku-Next','moe.shizuku.privileged.api',r'shizuku-next|shizuku-v[\w.()\-]+-next'),
    ('roro2239/Stellar','roro.stellar.manager',r'stellar-v[\w.()\-]+-release'),
    ('thejaustin/ShizukuPlus','af.shizuku.plus.api',r'Shizuku\+-v?[0-9][\w.()\-]+'),
    ('xeonleonreal/Xhizuku','xeonleon.xhizuku',r'xhizuku-v[\w.()\-]+-release'),
    ('d4rken-org/porter','eu.darken.porter',r'porter-v[\w.()\-]+-release'),
    ('HmnDev-Tech/shevery','com.hamondev.shevery',r'shevery-v[\w.()\-]+-release'),
    ('qianyumeng0228/ShizukuX','xyz.shizuku.extra.api',r'ShizukuX-v[\w.()\-]+'),
    ('cr1437/Shizako','com.churan.shizako',r'shizako-[\w.()\-]+-release'),
)
REPO=re.compile(r'[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+')
NO_BUILD=re.compile(r'(?:^|[-_.+])(?:debug|unsigned|drop[-_.]?in|compat(?:[-_.]?hub)?|test|split|snapshot|nightly|alpha|beta|preview|rc\d*)(?:[-_.+]|$)',re.I)
TAG=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.()+-]{0,95}')
LIMIT=24*1024**2
INTERVAL=5400
MATCH_DIGEST=re.compile(r'sha256:[0-9a-f]{64}',re.I)


def path_matches(url,repo,suffix):
    if not isinstance(url,str) or any(ord(c)<33 or c=='\\' for c in url):return False
    try:p=urlsplit(url)
    except ValueError:return False
    prefix='/'+repo+'/'
    decoded=unquote(p.path)
    return (p.scheme=='https' and p.netloc.lower()=='github.com' and not p.query and not p.fragment
            and decoded[:len(prefix)].casefold()==prefix.casefold() and decoded[len(prefix):]==suffix)


def choices(releases,repo,edition,*,rc=False):
    for rel in releases if isinstance(releases,list) else ():
        if not isinstance(rel,dict):continue
        tag=rel.get('tag_name')
        if rel.get('draft') or not isinstance(tag,str) or not TAG.fullmatch(tag):continue
        if (rc and not porter_rc_asset(repo,tag,f'porter-{tag}-release.apk')) or (
                not rc and (rel.get('prerelease') or NO_BUILD.search(tag))):continue
        if not path_matches(rel.get('html_url'),repo,'releases/tag/'+tag):continue
        assets=[]
        for a in rel.get('assets',[]):
            name=a.get('name')
            if (not isinstance(name,str) or not name.lower().endswith('.apk')
                or (not porter_rc_asset(repo,tag,name) if rc else NO_BUILD.search(name))
                or not re.fullmatch(edition,name[:-4],re.I)
                or a.get('state')!='uploaded' or type(a.get('id')) is not int
                or type(a.get('size')) is not int or not (0<a['size']<=LIMIT)
                or not path_matches(a.get('browser_download_url'),repo,'releases/download/'+tag+'/'+name)):
                continue
            assets.append(a)
        if assets:
            return rel,sorted(assets,key=lambda a:(a['name']!='shizuku-next.apk',a['name']))[0]
    return None,None


def detect_fork_leads(api,state,stamp):
    if state.get('forkChecked',0) and stamp-state['forkChecked']<86400:
        return
    rows,_=api.get('/repos/'+UPSTREAM+'/forks?sort=newest&per_page=30')
    if not isinstance(rows,list):
        return
    known={x[0].casefold() for x in PROJECTS}
    pending=state.setdefault('forkLeads',{})
    for repo in rows:
        name=repo.get('full_name','')
        key=name.casefold()
        if (REPO.fullmatch(name) and name.split('/')[-1] not in ('.','..') and key not in known and repo.get('fork') is True
            and repo.get('private') is False and not repo.get('disabled') and not repo.get('archived')):
            pending.setdefault(key,{'repository':name,'seenAt':stamp,'status':'needs_provider_review'})
    if len(pending)>90:
        state['forkLeads']=dict(sorted(pending.items(),key=lambda kv:kv[1]['seenAt'],reverse=True)[:90])
    state['forkChecked']=stamp


def fingerprint(rel,a):
    return [rel.get('id'),rel['tag_name'],a['id'],a.get('digest'),a.get('updated_at'),a['size'],a['name'],a['browser_download_url']]


def verify_release(api,inspect,repo,package,rel,a,prior):
    with tempfile.TemporaryDirectory(prefix='corefetch-provider-') as d:
        path=Path(d)/'provider.apk'
        digest=api.download(a['browser_download_url'],path,LIMIT)
        expect=a.get('digest')
        if path.stat().st_size!=a['size'] or (isinstance(expect,str) and MATCH_DIGEST.fullmatch(expect) and digest!=expect[7:].lower()):
            return 'asset_mismatch',None
        signed=verify_signers(path)
        if signed['status']!='verified':
            return ('pending_signature' if signed['status']=='unavailable' else 'invalid_signature'),None
        out=inspect('provider',path)
    if out['package']!=package or out['debuggable'] or out['split'] or out['testOnly']:
        return 'wrong_package_or_build',None
    if prior and prior.get('apk'):
        certs=verified_signers(prior['apk'])
        if certs and tuple(signed['signerSha256Set'])!=certs:
            return 'signer_changed',None
        before,after=prior.get('versionCode'),out.get('versionCode')
        if str(before).isdigit() and str(after).isdigit() and int(after)<int(before):
            return 'version_rollback',None
    app={'package':package,'repository':repo,'releaseTag':rel['tag_name'],'releaseUrl':rel['html_url'],
         'versionCode':out.get('versionCode'),'versionName':out.get('versionName'),'publishedAt':rel.get('published_at'),
         'embeddedIcon':out.get('embeddedIcon'),
         'apk':{'name':a['name'],'download':a['browser_download_url'],'size':a['size'],
                'sha256':digest,**signing_fields(signed)}}
    copy_manifest_fields(app['apk'],out)
    if porter_rc_asset(repo,rel['tag_name'],a['name']):
        app['providerChannel']='rc'
    return 'verified',app


def refresh(api,state,stamp,inspect,max_probes=9,max_downloads=6,soft_error=(OSError,ValueError,TimeoutError)):
    entries=state.setdefault('entries',{})
    def verifier_retry(entry):
        return entry.get('status')=='pending_signature' and entry.get('verifierRev')!=VERIFIER_REV
    if any(verifier_retry(e) for e in entries.values()):
        max_downloads=max(max_downloads,8)  # bounded one-off recovery after a verifier upgrade
    metrics={'probes':0,'downloads':0,'newVerified':0,'cached':0,'held':0,'errors':0}
    try:
        detect_fork_leads(api,state,stamp)
    except soft_error:
        metrics['errors']+=1
    def policy_retry(repo,entry):
        return repo.casefold()==PORTER.casefold() and entry.get('rcPolicy')!=RC_POLICY_REV
    def rank(p):
        v=entries.get(p[0].casefold(),{})
        return (not policy_retry(p[0],v),v.get('last',0),PROJECTS.index(p))
    for repo,pack,pattern in sorted(PROJECTS,key=rank):
        key=repo.casefold()
        entry=entries.setdefault(key,{})
        if metrics['probes']>=max_probes:break
        recovery=verifier_retry(entry) or policy_retry(repo,entry)
        if entry.get('last') and stamp-entry['last']<INTERVAL and not recovery:continue
        api.check()
        metrics['probes']+=1
        entry['last']=stamp
        try:
            sent_etag=None if recovery else entry.get('etag')
            rels,etag=api.get('/repos/'+repo+'/releases?per_page=20',sent_etag)
            if rels is None and etag and etag==sent_etag:
                metrics['cached']+=1
                continue
            rel,a=choices(rels,repo,pattern)
            if not a:
                # New pre-releases can occupy all 20 rows without removing the
                # publisher's latest stable release.
                latest,_=api.get('/repos/'+repo+'/releases/latest')
                if isinstance(latest,dict):
                    rel,a=choices([latest],repo,pattern)
            if not a and repo.casefold()==PORTER.casefold():
                rel,a=choices(rels,repo,pattern,rc=True)
            if not a:
                if repo.casefold()==PORTER.casefold():entry['rcPolicy']=RC_POLICY_REV
                # Do not keep stale direct links when no eligible asset exists.
                entry.update(status='no_stable_asset',etag=etag)
                continue
            if repo.casefold()==PORTER.casefold():entry['rcPolicy']=RC_POLICY_REV
            m=fingerprint(rel,a)
            if entry.get('marker')==m and entry.get('status') in ('verified','signer_changed','wrong_package_or_build','invalid_signature','version_rollback'):
                entry['etag']=etag
                metrics['cached']+=1
                continue
            if metrics['downloads']>=max_downloads:
                entry['status']='download_queued'
                entry['etag']=None
                if repo.casefold()==PORTER.casefold():entry.pop('rcPolicy',None)
                # Revisit before a successfully checked row on the next run.
                entry['last']=stamp-INTERVAL
                continue
            metrics['downloads']+=1
            prior=entry.get('verified') or {}
            if (prior.get('apk') or {}).get('download')==a['browser_download_url'] and entry.get('marker')!=m:
                entry['status']='pending_verification'
            status,ap=verify_release(api,inspect,repo,pack,rel,a,entry.get('verified'))
            entry.update(status=status,marker=m,verifierRev=VERIFIER_REV,
                         etag=None if status in ('pending_signature','asset_mismatch') else etag)
            if ap:
                entry['verified']=ap
                metrics['newVerified']+=1
            elif status!='pending_signature':
                metrics['held']+=1
        except soft_error:
            entry['etag']=None
            metrics['errors']+=1
    metrics['verifiedAvailable']=len(public_records(state))
    metrics['forksToReview']=len(state.get('forkLeads',{}))
    return metrics


def public_records(state):
    records=[]
    for repo,pkg,_ in PROJECTS:
        entry=state.get('entries',{}).get(repo.casefold()) or {}
        if entry.get('status')=='verified' and isinstance(app:=entry.get('verified'),dict):
            records.append(app)
    return records


DOWNLOAD_HOLD=frozenset(('no_stable_asset','asset_mismatch','wrong_package_or_build',
                         'signer_changed','invalid_signature','version_rollback','pending_verification'))

def download_holds(state):
    holds=[]
    for repo,pkg,_ in PROJECTS:
        entry=state.get('entries',{}).get(repo.casefold()) or {}
        if entry.get('status') in DOWNLOAD_HOLD:
            holds.append({'repository':repo,'package':pkg})
    return holds
