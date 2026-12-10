"""Verify only the candidate repositories found by the Cloudflare discovery queue."""
import argparse
import copy
import datetime as dt
import os
from pathlib import Path
import time
from collections import Counter

from apk_signatures import command as signer_command, verified_signers
from bot import Github, REPO, Stop, check_repo, emit, obj, register, save

ROLES = frozenset(('mandatory', 'optional', 'secondary'))


def names(value):
    result = {}
    for slug in value.split(','):
        slug = slug.strip()
        if not REPO.fullmatch(slug) or slug.rsplit('/', 1)[1] in {'.', '..'}:
            raise ValueError('Invalid GitHub owner/repository')
        result.setdefault(slug.casefold(), slug)
    if not 1 <= len(result) <= 12:
        raise ValueError('Use between 1 and 12 discovery candidates')
    return tuple(result.values())


def admissible(app):
    code = app.get('versionCode')
    return bool(app.get('package') and app.get('shizukuRole') in ROLES
                and app.get('distribution', 'github') == 'github'
                and not isinstance(code, bool) and str(code).isdigit() and int(code) > 0
                and verified_signers(app.get('apk')) and app.get('releaseTag'))


def verify_candidate(api, state, slug, seen, stamp, scanner=check_repo):
    repo, _ = api.get('/repos/' + slug)
    if (not isinstance(repo, dict) or repo.get('private') is not False or repo.get('archived')
            or not isinstance(repo.get('id'), int) or not isinstance(repo.get('full_name'), str)
            or repo['full_name'].casefold() != slug.casefold()):
        return 'not_public_or_moved'
    key = str(repo['id'])
    current = state['repos'].get(key, {})
    if current.get('apps'):
        return 'already_indexed'
    staging = {'repos': {key: copy.deepcopy(current) if current else {'last': 0}}}
    register(staging, repo)
    row = staging['repos'][key]
    row.pop('etag', None)
    outcome = scanner(api, row, 6, stamp)
    if outcome != 'indexed' or row.get('retry'):
        return outcome if outcome != 'indexed' else 'deferred_incomplete_scan'
    accepted = [a for a in row.get('apps', []) if admissible(a) and a['package'] not in seen
                and str(a.get('repository', '')).casefold() == slug.casefold()]
    if not accepted or len({a['package'] for a in accepted}) != len(accepted):
        return 'no_new_eligible_package'
    row['apps'] = accepted
    row['last'] = stamp
    state['repos'][key] = row
    seen.update(a['package'] for a in accepted)
    return 'accepted'


def merge_public(before, candidate, allowed):
    """Retain all public entries/providers; never replace an existing package."""
    if not isinstance(before['apps'], list) or not before['apps']:
        raise ValueError('A nonempty public baseline is mandatory')
    seen = {a['package'] for a in before['apps']}
    if len(seen) != len(before['apps']):
        raise ValueError('Duplicate packages in the public baseline')
    additions = []
    for app in candidate['apps']:
        if (str(app.get('repository', '')).casefold() in allowed and admissible(app)
                and app['package'] not in seen):
            additions.append(app)
            seen.add(app['package'])
    return {**before, 'apps': before['apps'] + additions,
            'generatedAt': (candidate.get('generatedAt') or before.get('generatedAt')) if additions else before.get('generatedAt')}, len(additions)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace', type=Path, required=True)
    p.add_argument('--repos', required=True)
    p.add_argument('--published', required=True, type=Path)
    args = p.parse_args()
    try:
        slugs = names(args.repos)
    except ValueError as exc:
        p.error(str(exc))
    if not signer_command() or os.getenv('COREFETCH_VERIFY_APK_SIGNATURE') == '0':
        p.error('Android apksigner is required.')
    os.environ['COREFETCH_REQUIRE_APK_SIGNATURE'] = '1'
    state_path = args.workspace/'state.json'
    state = obj(state_path)
    if not state or not isinstance(state.get('repos'), dict) or (args.workspace/'output').exists():
        p.error('An existing catalog checkpoint and a fresh output directory are required.')
    api = Github(os.getenv('GH_TOKEN', ''), 200, time.monotonic()+18*60)
    now = dt.datetime.now(dt.timezone.utc)
    seen = {a['package'] for row in state['repos'].values() for a in row.get('apps', [])}
    baseline = obj(args.published)
    if not isinstance(baseline, dict) or not isinstance(baseline.get('apps'), list) or not baseline['apps']:
        p.error('An existing published catalog is required for deduplication.')
    seen.update(a['package'] for a in baseline['apps'])
    results = Counter()
    total = len(seen)
    for slug in slugs:
        try:
            api.check()
            status = verify_candidate(api,state,slug,seen,int(now.timestamp()))
        except Stop:
            results['deferred_budget'] += len(slugs)-sum(results.values())
            break
        except (OSError, ValueError, TimeoutError):
            status = 'deferred_source'
        print(f'{slug}: {status}')
        results[status] += 1
    print(f'Targeted discovery results: {dict(results)}; GitHub requests: {api.calls}')
    if results['accepted']:
        emit(state,args.workspace/'output',{
            'at':now.isoformat(),'checked':sum(results.values())-results['deferred_budget'],'apiRequests':api.calls,
            'newRepositories':results['accepted'],'newApps':len(seen)-total,
            'results':dict(results),'status':'Targeted discovery verified','mode':'discovery_batch',
        })
        save(state_path,state)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
