"""Collect and apply GitHub metrics for unchanged, already-published releases."""
import argparse
import copy
import json
import os
from pathlib import Path
import re
import sys
import time

from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'site')]
from catalog_metrics import count, release_asset_key
from experimental_releases import BETA, safe_tag
from publish_details import release_index

REPO = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z')
SHA = re.compile(r'[a-f0-9]{64}\Z')
CATALOG = 'https://corefetch.siwane.xyz/catalog.json'
API = 'https://api.github.com'
BATCH = 20
MAX_BATCHES = 64
RESERVE = 350
MAX_RESPONSE = 24 * 1024 * 1024
VALID_DISTRIBUTIONS = (None, '', 'github')
GRAPHQL = ('nameWithOwner isPrivate stargazerCount latestRelease{tagName isDraft isPrerelease '
           'releaseAssets(first:50){nodes{name size digest downloadUrl downloadCount}}}')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(url, token=None, data=None):
    headers = {'Accept': 'application/json', 'User-Agent': 'CoreFetch-Published-Metrics'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    if data is not None:
        headers['Content-Type'] = 'application/json'
    with build_opener(NoRedirect).open(Request(url, data=data, headers=headers), timeout=12) as response:
        body = response.read(MAX_RESPONSE+1)
        if len(body)>MAX_RESPONSE:
            raise ValueError('Metrics response too large')
        return json.loads(body)


def repos_for(catalog):
    repos = {}
    for app in catalog['apps']:
        repo = app.get('repository')
        tag = app.get('releaseTag')
        if (not isinstance(repo,str) or not REPO.fullmatch(repo) or repo.rsplit('/',1)[1] in ('.','..')
                or app.get('distribution') not in VALID_DISTRIBUTIONS
                or app.get('shizukuRole') not in ('mandatory','optional','secondary')
                or not safe_tag(tag) or BETA.search(tag)
                or not any(asset_key(repo,tag,a) for a in assets(app))):
            continue
        repos.setdefault(repo.casefold(), (repo,set()))[1].add(tag)
    return repos


def assets(app):
    variants = app.get('variants')
    yield app.get('apk')
    if isinstance(variants,list):
        yield from variants


def asset_key(repo,tag,apk, url_field='download'):
    if not isinstance(apk,dict):
        return None
    name,size = apk.get('name'),apk.get('size')
    if (not isinstance(name,str) or not name.lower().endswith('.apk') or type(size) is not int or size<=0
            or release_asset_key(repo,tag,name,apk.get(url_field)) != (tag,name)):
        return None
    return name,size


def collect_batch(token, batch, call=request):
    query = '{rateLimit{remaining} '+' '.join(
        'r'+str(i)+':repository(owner:'+json.dumps(repo.split('/')[0])+',name:'
        +json.dumps(repo.split('/')[1])+'){'+GRAPHQL+'}' for i,(repo,_) in enumerate(batch))+'}'
    payload = call(API+'/graphql',token,json.dumps({'query':query}).encode())
    data = payload.get('data') or {}
    remaining = data.get('rateLimit',{}).get('remaining')
    if type(remaining) is not int:
        raise ValueError('No API budget information')
    failed = {tuple(error.get('path') or ())[:1] for error in payload.get('errors') or []}
    result={}
    for i,(repo,tags) in enumerate(batch):
        alias='r'+str(i)
        row=data.get(alias)
        if ((alias,) in failed or not isinstance(row,dict) or row.get('isPrivate') is not False
                or str(row.get('nameWithOwner')).casefold()!=repo.casefold()):
            continue
        release=row.get('latestRelease')
        if not isinstance(release,dict) or release.get('isDraft') is not False or release.get('isPrerelease') is not False:
            continue
        tag=release.get('tagName')
        if not isinstance(tag,str) or tag not in tags:
            continue
        metrics,counted={},set()
        for raw in (release.get('releaseAssets') or {}).get('nodes') or []:
            value=count(raw.get('downloadCount')) if isinstance(raw,dict) else None
            key=asset_key(repo,tag,raw,'downloadUrl')
            digest=(raw.get('digest') or '') if key else ''
            digest=digest.removeprefix('sha256:') if isinstance(digest,str) else ''
            if not key or not SHA.fullmatch(digest) or value is None:
                continue
            if key in counted:
                metrics.pop(key,None)
                continue
            counted.add(key)
            metrics[key]=[key[0],key[1],digest,value]
        result[repo.casefold()]={'tag':tag,'stars':count(row.get('stargazerCount')),'assets':list(metrics.values())}
    return result, remaining


def collect(token, catalog, call=request):
    due=list(sorted(repos_for(catalog).items()))
    # Rotate a catalog above the safety cap across scheduled slots.
    if len(due)>BATCH*MAX_BATCHES:
        offset=(int(time.time())//7200 * BATCH*MAX_BATCHES) % len(due)
        due=(due[offset:]+due[:offset])[:BATCH*MAX_BATCHES]
    found={}
    repos=[value for _,value in due]
    deadline=time.monotonic()+150
    for i in range(0,len(repos),BATCH):
        if time.monotonic()>=deadline:
            break
        try:
            observed,remaining=collect_batch(token,repos[i:i+BATCH],call)
        except (ValueError, OSError):
            # Keep successfully observed batches, never infer a default on timeout.
            break
        found.update(observed)
        if remaining<RESERVE:
            break
    return found


def eligible_metrics(catalog, observed):
    """Keep a staging file small, numeric and scoped to an actual catalog delta."""
    result={}
    for app in catalog['apps']:
        repo=str(app.get('repository',''))
        obs=observed.get(repo.casefold())
        if not obs or app.get('distribution') not in VALID_DISTRIBUTIONS or obs.get('tag')!=app.get('releaseTag'):
            continue
        tag=obs['tag']
        if count(obs.get('stars')) is not None and app.get('githubStars')!=obs['stars']:
            result[repo.casefold()]=obs
        expected={tuple(metric[:2]):metric[-1] for metric in obs['assets']}
        if any(k in expected and a.get('downloadCount')!=expected[k] for a in assets(app) if (k:=asset_key(repo,tag,a))):
            result[repo.casefold()]=obs
    return result


def patch(current, checkpoint, observed):
    """Do not borrow counts across packages, tags, URLs, asset sizes or digests."""
    output=copy.deepcopy(current)
    state=copy.deepcopy(checkpoint)
    indexed={}
    for row in state['repos'].values():
        repo=str(row.get('repo',{}).get('name','')).casefold()
        if repo in indexed:
            indexed[repo]=None   # ambiguous internal owner; ignore
        else:
            indexed[repo]=row
    changed=0
    for app in output['apps']:
        repo=str(app.get('repository',''))
        key=repo.casefold()
        tag=app.get('releaseTag')
        if app.get('distribution') not in VALID_DISTRIBUTIONS or app.get('shizukuRole') not in ('mandatory','optional','secondary'):
            continue
        row=indexed.get(key)
        metric=observed.get(key)
        if not row or not metric or metric.get('tag')!=tag or row.get('retry') or row.get('state') in ('partial','review','no_release_apk','no_signal'):
            continue
        # A newer private checkpoint or a same-tag content replacement must not
        # receive the older catalog observation during rollout.
        matches=[a for a in row.get('apps',[]) if a.get('package')==app.get('package') and a.get('releaseTag')==tag]
        if len(matches)!=1:
            continue
        private=matches[0]
        if any(private.get(k)!=app.get(k) for k in ('versionCode','publishedAt')):
            continue
        current_keys={asset_key(repo,tag,a) for a in assets(app)}
        internal={}
        for private_asset in assets(private):
            private_key=asset_key(repo,tag,private_asset)
            if private_key:
                internal[private_key]=None if private_key in internal else private_asset
        if not ((current_keys & internal.keys()) - {None}):
            continue
        observations={}
        for item in metric.get('assets',[]):
            if not isinstance(item,list) or len(item)!=4:
                continue
            name,size,digest,value=item
            if not isinstance(name,str) or type(size) is not int or size<=0 or not isinstance(digest,str) or not SHA.fullmatch(digest) or count(value) is None:
                continue
            k=(name,size)
            observations[k]=None if k in observations else (digest,value)
        main_key=asset_key(repo,tag,app.get('apk'))
        main=internal.get(main_key) or {}
        main_sample=observations.get(main_key)
        if main_sample and main.get('sha256') and main_sample[0]!=main['sha256']:
            continue
        original=copy.deepcopy(app)
        if (stars:=count(metric.get('stars'))) is not None:
            app['githubStars']=stars
            row['repo']['githubStars']=stars
        for a in assets(app):
            k=asset_key(repo,tag,a)
            if not k or not internal.get(k) or not observations.get(k):
                continue
            previous=internal[k]
            digest,value=observations[k]
            if previous.get('sha256')==digest:
                a['downloadCount']=value
                previous['downloadCount']=value
        changed+=app!=original
    return output,state,changed


def allowed_to_write(token, call=request):
    try:
        result=call(API+'/repos/elhizazi1/CoreFetch-Bot/actions/workflows/shizuku-catalog.yml/runs?per_page=20',token)
        runs=result.get('workflow_runs')
        return isinstance(runs,list) and all(row.get('status')=='completed' for row in runs)
    except (ValueError, OSError):
        return False


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('collect','apply','check'))
    p.add_argument('--observed',type=Path)
    p.add_argument('--private',type=Path)
    args=p.parse_args()
    token=os.environ.get('GH_TOKEN')
    if not token:
        p.error('Missing GitHub token')
    if args.action=='check':
        return 0 if allowed_to_write(token) else 1
    if not args.observed:
        p.error('Missing staged observation path')
    if args.action=='collect':
        catalog=request(CATALOG)
        metrics=eligible_metrics(catalog,collect(token,catalog))
        if metrics:
            save(args.observed,metrics)
        print(f'Metrics candidates: {len(metrics)} repositories.')
        return
    if not args.private:
        p.error('Missing private checkout')
    if not args.observed.is_file() or not allowed_to_write(token):
        print('Priority workflow active or metrics unavailable; skipped publishing.')
        return
    public=args.private/'public'
    catalog_path=public/'catalog.json'
    state_path=args.private/'state.json'
    watch_path=public/'release-watch.json'
    new,state,changed=patch(load(catalog_path),load(state_path),load(args.observed))
    if not changed:
        print('No current metric changes to publish.')
        return
    watch=load(watch_path)
    if not isinstance(watch,dict):
        raise ValueError('Release watch index missing')
    watch.update(release_index(new))
    # Keep the site's catalog generation date and independent acknowledgements.
    save(catalog_path,new)
    save(state_path,state)
    watch_path.write_text(json.dumps(watch,ensure_ascii=True,separators=(',',':')),encoding='utf-8')
    print(f'Updated metrics on {changed} catalog entries.')


if __name__=='__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError):
        sys.exit('Metrics processing stopped; nothing was pushed.')
