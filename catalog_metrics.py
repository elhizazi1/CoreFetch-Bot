"""Bounded GitHub statistics refresh, independent of APK analysis."""
from urllib.parse import unquote, urlsplit

MAX_COUNT = 2_147_483_647
REFRESH_AGE = 24 * 60 * 60
MAX_BATCH = 20


def count(value):
    return value if type(value) is int and 0 <= value <= MAX_COUNT else None


def copy_count(dst, key, value):
    value = count(value)
    if value is not None:
        dst[key] = value


def release_asset_key(repo, tag, name, url):
    if not all(isinstance(v, str) and v for v in (repo, tag, name, url)):
        return None
    if any(c in url for c in ('\r', '\n', '\t', '\\')) or '/' in name:
        return None
    try:
        p = urlsplit(url)
    except ValueError:
        return None
    prefix = '/' + repo + '/releases/download/'
    path = unquote(p.path)
    if (p.scheme != 'https' or p.netloc.lower() != 'github.com' or p.query or p.fragment
            or path[:len(prefix)].casefold() != prefix.casefold()
            or path[len(prefix):] != f'{tag}/{name}'):
        return None
    return tag, name


def update_downloads(row, releases):
    # GitHub's release response supplies an individual asset's count, not a
    # release total. Never copy it to another variant or a mirror.
    repo = row['repo']['name']
    observed = {}
    for release in releases if isinstance(releases, list) else []:
        if release.get('draft'):
            continue
        tag = release.get('tag_name')
        for a in release.get('assets', []):
            if a.get('state') != 'uploaded':
                continue
            key = release_asset_key(repo, tag, a.get('name'), a.get('browser_download_url'))
            value = count(a.get('download_count'))
            if key and value is not None:
                observed[key] = a, value

    def apply(tag, target, known_id=None):
        if not isinstance(target, dict):
            return
        key = release_asset_key(repo, tag, target.get('name'), target.get('download'))
        if key not in observed:
            return
        src, value = observed[key]
        stored_id = target.get('id', known_id)
        if stored_id is not None and stored_id != src.get('id'):
            return
        if target.get('size') != src.get('size'):
            return
        digest = src.get('digest')
        stored_digest = target.get('sha256')
        if isinstance(digest, str) and digest.startswith('sha256:') and stored_digest and digest[7:] != stored_digest:
            return
        target['downloadCount'] = value

    for app in row.get('apps', []):
        apply(app.get('releaseTag'), app.get('apk'))
        for apk in app.get('variants', []):
            apply(app.get('releaseTag'), apk)
    for review in row.get('reviews', []):
        apply(review.get('releaseTag'), review.get('verifiedApk'))
    beta = row.get('betaReleaseRecord') or {}
    if beta.get('status') == 'verified' and isinstance(app := beta.get('lastGood'), dict):
        marker = beta.get('marker') or []
        apply(app.get('releaseTag'), app.get('apk'), marker[2] if len(marker) > 2 else None)


def refresh(api, rows, stamp, limit=MAX_BATCH):
    """At most 40 extra API calls per run, no downloads or source probes."""
    def eligible(row):
        return (row.get('apps') or any(r.get('verifiedApk') for r in row.get('reviews', []))
                or (row.get('betaReleaseRecord') or {}).get('status') == 'verified')

    due = [r for r in rows if eligible(r) and stamp-r.get('catalogStatsChecked', 0) >= REFRESH_AGE]
    due.sort(key=lambda r: (r.get('catalogStatsChecked', 0), r['repo']['name'].casefold()))
    tried = 0
    for row in due[:max(0, min(limit, MAX_BATCH))]:
        # Keep enough shared budget to allow discovery and APK checks.
        if api.budget-api.calls <= 60:
            break
        name = row['repo']['name']
        row['catalogStatsChecked'] = stamp
        tried += 1
        try:
            repo, _ = api.get('/repos/' + name)
            if isinstance(repo, dict) and isinstance(full := repo.get('full_name'), str) and full.casefold() == name.casefold():
                copy_count(row['repo'], 'githubStars', repo.get('stargazers_count'))
        except (OSError, ValueError):
            pass
        try:
            rels, _ = api.get('/repos/' + name + '/releases?per_page=20')
            update_downloads(row, rels)
        except (OSError, ValueError):
            pass
    return tried
