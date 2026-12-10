"""Verify targeted updates using the regular scanner; emit only a staged checkpoint."""
import argparse
import copy
import datetime as dt
import os
import time
from urllib.parse import urlsplit
from collections import Counter
from pathlib import Path

from apk_signatures import command as signer_command, verified_signers
from bot import Github, REPO, Stop, check_repo, emit, obj, save

RELEASE_FIELDS = (
    'releaseTag', 'version', 'versionName', 'versionCode', 'releaseUrl',
    'publishedAt', 'apk', 'variants', 'changelog',
)

DISPLAY_LIMITS = {'shortDescription': 280, 'longDescription': 6000}
DISPLAY_FIELDS = frozenset((*DISPLAY_LIMITS, 'screenshots'))
# Do not replace a maintained publisher description with a fallback on a
# temporary upstream failure. GitHub repository summaries are the last fallback.
DISPLAY_PRIORITY = {'shizu_store.json': 0, 'Fastlane': 1, 'README': 2,
                    'repository asset': 3}


def screenshot_url(value):
    if (not isinstance(value, str) or len(value) > 2048 or not value or
            any(c.isspace() or ord(c) < 32 for c in value)):
        return False
    try:
        parsed = urlsplit(value)
        return (parsed.scheme == 'https' and bool(parsed.hostname) and
                parsed.username is None and parsed.password is None)
    except ValueError:
        return False


def display_patch(old, new):
    """A missing, lower priority, or invalid field never clears good data."""
    patch = {}
    previous_sources = old.get('sources') if isinstance(old.get('sources'), dict) else {}
    current_sources = new.get('sources') if isinstance(new.get('sources'), dict) else {}
    for field in DISPLAY_FIELDS:
        value = new.get(field)
        if field == 'screenshots':
            if not isinstance(value, list) or not 1 <= len(value) <= 20 or not all(map(screenshot_url, value)):
                continue
            value = list(dict.fromkeys(value))
        else:
            if not isinstance(value, str) or not value.strip():
                continue
            value = value.strip()[:DISPLAY_LIMITS[field]]
        if previous_sources.get(field) in DISPLAY_PRIORITY and (
                DISPLAY_PRIORITY.get(current_sources.get(field), 99) >
                DISPLAY_PRIORITY[previous_sources[field]]):
            continue
        if value != old.get(field):
            patch[field] = value
    return patch


def version_code(record):
    value = record.get('versionCode')
    if isinstance(value, bool) or not str(value).isdigit():
        raise ValueError('Missing Android version code')
    return int(value)

def instant(value):
    try:
        parsed = dt.datetime.fromisoformat(value)
        if parsed.tzinfo:
            return parsed
    except (TypeError, ValueError):
        pass
    raise ValueError('Missing release publication date')

def packages(rows):
    result = {app['package']: app for app in rows}
    if len(result) != len(rows) or not result:
        raise ValueError('Ambiguous package coverage')
    return result

def merge_release(old, new):
    if old['package'] != new['package'] or old['repository'].casefold() != new['repository'].casefold():
        raise ValueError('Package owner changed')
    if old.get('shizukuRole') != new.get('shizukuRole'):
        raise ValueError('Shizuku classification changed')
    if new['releaseTag'] == old['releaseTag']:
        if all(new.get(key) == old.get(key) for key in ('versionCode', 'apk', 'variants')):
            return old
        raise ValueError('Existing tag changed; defer to the regular scan')
    previous_code = version_code(old)
    if version_code(new) <= previous_code or instant(new['publishedAt']) <= instant(old['publishedAt']):
        raise ValueError('Not a forward update')
    expected = verified_signers(old.get('apk'))
    if not expected or verified_signers(new.get('apk')) != expected:
        raise ValueError('Unknown or changed APK signature')
    for variant in new.get('variants', []):
        if verified_signers(variant) != expected or version_code(variant) <= previous_code:
            raise ValueError('Variant does not pass the update guard')
    merged = copy.deepcopy(old)
    for key in RELEASE_FIELDS:
        if key in new:
            merged[key] = copy.deepcopy(new[key])
        elif key in ('variants', 'changelog'):
            merged.pop(key, None)
    revised_display = display_patch(old, new)
    merged.update(revised_display)
    if revised_display and isinstance(sources := new.get('sources'), dict):
        merged_sources = copy.deepcopy(merged.get('sources') or {})
        for field in revised_display:
            if sources.get(field) in DISPLAY_PRIORITY:
                merged_sources[field] = sources[field]
        if merged_sources:
            merged['sources'] = merged_sources
    return merged

class ReleaseFeed:
    """Observe the full verifier's feed response without making a second request."""
    def __init__(self, api, slug):
        self.api = api
        self.path = '/repos/' + slug + '/releases?per_page=20'
        self.notes = {}

    def __getattr__(self, name):
        return getattr(self.api, name)

    def get(self, path, etag=None):
        data, response_etag = self.api.get(path, etag)
        if path == self.path and isinstance(data, list):
            self.notes = {row['tag_name']: row.get('body') for row in data
                          if isinstance(row, dict) and isinstance(row.get('tag_name'), str)}
        return data, response_etag

def refresh(api, state, slug, stamp, scan=check_repo):
    eligible = [key for key, row in state['repos'].items()
                if row.get('repo', {}).get('name', '').casefold() == slug.casefold()
                and row.get('apps')]
    if len(eligible) != 1:
        return 'not_indexed'
    key, = eligible
    old_row = state['repos'][key]
    working = copy.deepcopy(old_row)
    feed = ReleaseFeed(api, old_row['repo']['name'])
    result = scan(feed, working, 6, stamp, refresh_source=False, refresh_dex=False)
    if result == 'unchanged':
        return 'unchanged'
    if result != 'indexed' or working.get('retry'):
        return 'deferred_incomplete_scan'
    try:
        before = packages(old_row['apps'])
        after = packages(working['apps'])
        if before.keys() != after.keys():
            raise ValueError('Package coverage changed')
        for package, candidate in after.items():
            tag = candidate.get('releaseTag')
            provenance = candidate.get('sources')
            for field in DISPLAY_FIELDS:
                label = provenance.get(field) if isinstance(provenance, dict) else None
                if not isinstance(label, str) or label not in DISPLAY_PRIORITY:
                    candidate.pop(field, None)
            if tag == before[package].get('releaseTag') or tag not in feed.notes:
                continue
            # The publisher's pinned shizu_store.json can still describe the
            # previous version. Use the release's own notes for this new tag.
            notes = feed.notes[tag]
            if isinstance(notes, str) and notes.strip():
                candidate['changelog'] = notes.strip()[:6000]
            else:
                candidate.pop('changelog', None)
        merged = [merge_release(app, after[app['package']]) for app in old_row['apps']]
    except (KeyError, ValueError) as exc:
        print(f'{slug}: {exc}')
        return 'deferred_update_guard'
    if merged == old_row['apps']:
        return 'unchanged'
    # Do not advance regular-scan caches, discovery or last scan times: the
    # full pass must still revisit metadata and other distributions normally.
    old_row['apps'] = merged
    return 'updated'

MAX_BATCH = 6

def target_repositories(value):
    by_key = {}
    for slug in value.split(','):
        slug = slug.strip()
        if not REPO.fullmatch(slug) or slug.rsplit('/', 1)[1] in {'.', '..'}:
            raise ValueError('Invalid GitHub owner/repository.')
        by_key.setdefault(slug.casefold(), slug)
    if len(by_key) > MAX_BATCH:
        raise ValueError('Too many repositories for a targeted run.')
    return tuple(by_key.values())

def batch_targets(value):
    parts={}
    for entry in value.split(','):
        slug, separator, commit = entry.strip().partition('@')
        target_repositories(slug)
        if separator and (len(commit)!=40 or any(c not in '0123456789abcdef' for c in commit)):
            raise ValueError('Invalid metadata commit.')
        key = slug.casefold()
        if key in parts and parts[key][1] != commit:
            raise ValueError('Conflicting targets for the same repository.')
        parts.setdefault(key, (slug, commit))
    if len(parts) > MAX_BATCH:
        raise ValueError('Too many repositories for a targeted run.')
    return tuple(parts.values())


def refresh_batch(api, state, slugs, stamp, scan=check_repo):
    results = Counter()
    for slug in slugs:
        try:
            api.check()
            if isinstance(slug, tuple):
                slug, sha = slug
            else:
                sha = ''
            if sha:
                from metadata_refresh import refresh_metadata
                status = refresh_metadata(api, state, slug, sha)
            else:
                status = refresh(api, state, slug, stamp, scan=scan)
        except Stop:
            results['deferred_budget'] += len(slugs) - sum(results.values())
            break
        except (OSError, ValueError) as exc:
            print(f'No update staged for {slug}: {type(exc).__name__}')
            status = 'deferred_source'
        print(f'{slug}: {status}')
        results[status] += 1
    return results

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace', type=Path, required=True)
    p.add_argument('--repo', required=True, help='One or more comma-separated indexed repositories')
    p.add_argument('--seconds', type=int, default=120)
    args = p.parse_args()
    try:
        slugs = batch_targets(args.repo)
    except ValueError as exc:
        p.error(str(exc))
    if not 1 <= args.seconds <= 120:
        p.error('Use a scan budget between 1 and 120 seconds.')
    if not signer_command() or os.getenv('COREFETCH_VERIFY_APK_SIGNATURE') == '0':
        p.error('Android apksigner is required.')
    os.environ['COREFETCH_REQUIRE_APK_SIGNATURE'] = '1'
    state_path = args.workspace / 'state.json'
    output = args.workspace / 'output'
    if output.exists():
        p.error('Use a fresh staging directory; output already exists.')
    state = obj(state_path)
    if not state or not isinstance(state.get('repos'), dict):
        p.error('An existing catalog checkpoint is required.')
    api = Github(os.getenv('GH_TOKEN', ''), 80, time.monotonic() + args.seconds)
    now = dt.datetime.now(dt.timezone.utc)
    results = refresh_batch(api, state, slugs, int(now.timestamp()))
    print(f'Targeted release results: {dict(results)}; GitHub requests: {api.calls}')
    if results['updated'] or results['metadata_checked']:
        emit(state, output, {
            'at': now.isoformat(), 'checked': sum(results.values()) - results['deferred_budget'],
            'apiRequests': api.calls, 'newRepositories': 0, 'newApps': 0,
            'results': dict(results), 'status': 'Targeted releases verified', 'mode': 'fast_release',
        })
        save(state_path, state)
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
