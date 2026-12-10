"""Fail closed if a targeted publish changes membership or unrelated app fields."""
import argparse
import json
from pathlib import Path

from fast_release import DISPLAY_FIELDS, display_patch, instant, version_code

# catalog build derives some release-specific fields from the new APK.
RELEASE_FIELDS = frozenset({
    'releaseTag', 'version', 'versionName', 'versionCode', 'releaseUrl',
    'publishedAt', 'apk', 'variants', 'changelog',
})

def identify(app):
    return app['package'], app.get('distribution') or 'github'

def app_map(catalog):
    rows = catalog['apps']
    mapped = {identify(row): row for row in rows}
    if not rows or len(mapped) != len(rows):
        raise ValueError("Empty or ambiguous catalog")
    return mapped

def verify(old, new, allowed_repos):
    before, after = app_map(old), app_map(new)
    if before.keys() != after.keys():
        raise ValueError("Targeted publish changed catalog membership")
    changed = 0
    for key, original in before.items():
        candidate = after[key]
        if original == candidate:
            continue
        if key[1] != 'github' or original.get('repository', '').casefold() not in allowed_repos:
            raise ValueError("Targeted publish changed an unrelated app")
        other = (set(original) | set(candidate)) - RELEASE_FIELDS - DISPLAY_FIELDS
        if any((field in original) != (field in candidate) or original.get(field) != candidate.get(field)
               for field in other):
            raise ValueError("Targeted publish changed non-release metadata")
        metadata = {k for k in DISPLAY_FIELDS
                    if (k in original) != (k in candidate) or original.get(k) != candidate.get(k)}
        if metadata and (
                metadata != display_patch(original, candidate).keys() or
                candidate.get('releaseTag') == original.get('releaseTag') or
                version_code(candidate) <= version_code(original) or
                instant(candidate.get('publishedAt')) <= instant(original.get('publishedAt'))):
            raise ValueError("Display metadata did not accompany a valid newer release")
        changed += 1
    if not changed:
        raise ValueError("No publishable release changes")
    return changed

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('before', type=Path)
    p.add_argument('after', type=Path)
    p.add_argument('repos')
    a = p.parse_args()
    repos = {r.strip().casefold() for r in a.repos.split(',')}
    try:
        n = verify(json.loads(a.before.read_text()), json.loads(a.after.read_text()), repos)
    except (ValueError, KeyError) as exc:
        p.error(str(exc))
    print(f'{n} release-only updates verified before publishing')

if __name__ == '__main__':
    main()
