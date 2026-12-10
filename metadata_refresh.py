"""Read display metadata at an exact public source commit without downloading APKs."""
from pathlib import Path
import re
import tempfile

from bot import add_display_fallbacks, fastlane_archive_text, inspect, metadata
from fast_release import DISPLAY_FIELDS, DISPLAY_PRIORITY, display_patch

COMMIT = re.compile(r'[a-f0-9]{40}\Z')


def refresh_metadata(api, state, slug, sha):
    if not COMMIT.fullmatch(sha):
        raise ValueError('Invalid metadata commit')
    matches = [row for row in state['repos'].values()
               if row.get('repo', {}).get('name', '').casefold() == slug.casefold() and row.get('apps')]
    if len(matches) != 1:
        return 'not_indexed'
    row = matches[0]
    full_name = row['repo']['name']
    commits, _ = api.get('/repos/' + full_name + '/commits/' + sha)
    if not commits or commits.get('sha') != sha:
        return 'deferred_metadata'
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'source.zip'
        api.download('https://codeload.github.com/' + full_name + '/zip/' + sha, path, 160*1024**2)
        src = inspect('source', path)
        if src.get('error'):
            return 'deferred_metadata'
        texts = fastlane_archive_text(path, src.get('metadata_paths', []))
        if texts is None:
            return 'deferred_metadata'
        src['fastlane_text'] = texts
    updated = []
    pinned_repo = {**row['repo'], 'branch': sha, 'description': row['repo'].get('description', '')}
    for app in row['apps']:
        if app.get('repository', '').casefold() != slug.casefold():
            return 'deferred_metadata'
        # Pin both reads: never blend the queued version with a newer branch.
        docs, add, at, got, _ = metadata(api, pinned_repo, sha, app['package'], src)
        add_display_fallbacks(api, pinned_repo, sha, src, add, at, got)
        labels = docs.get('sources', {})
        safe = {k: docs[k] for k in DISPLAY_FIELDS if labels.get(k) in DISPLAY_PRIORITY and k in docs}
        changes = display_patch(app, {**safe, 'sources': labels})
        updated.append({**app, **changes, **({'sources': {
            **(app.get('sources') or {}), **{k: labels[k] for k in changes}
        }} if changes else {})})
    row['apps'] = updated
    state.setdefault('metadataChecked', {})[slug.casefold()] = sha
    return 'metadata_checked'
