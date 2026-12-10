"""Pull owner-approved public suggestions into the normal CoreFetch scanner."""
import re
from urllib.parse import urlencode

QUEUE = 'elhizazi1/CoreFetch-Community'
APPROVE = re.compile(
    r'/approve[ \t]+https://github\.com/'
    r'([a-z0-9][a-z0-9-]{0,38}/[a-z0-9_.-]{1,100})/?',
    re.I,
)


def approved_repo(comment, owner_id):
    if comment.get('user', {}).get('id') != owner_id:
        return None
    match = APPROVE.fullmatch((comment.get('body') or '').strip())
    if match and match[1].rsplit('/', 1)[1] not in {'.', '..'}:
        return match[1]
    return None


def pull(api, state, register, *, limit=10):
    details, _ = api.get('/repos/' + QUEUE)
    if not details or details.get('private') or details.get('full_name', '').casefold() != QUEUE.casefold():
        return 0
    owner_id = details['owner']['id']
    imported = state.setdefault('communityImported', {})
    total = 0
    for page in range(1, 11):
        query = urlencode({'state': 'open', 'labels': 'catalog-approved',
                           'sort': 'created', 'direction': 'desc', 'per_page': 100, 'page': page})
        issues, _ = api.get(f'/repos/{QUEUE}/issues?' + query)
        if not issues:
            break
        for issue in issues:
            if 'pull_request' in issue or str(issue['number']) in imported:
                continue
            if not any(i.get('name') == 'catalog-approved' for i in issue.get('labels', [])):
                continue
            for cp in range(1, 6):
                if cp > 1 and not comments:
                    break
                comments, _ = api.get(
                    f'/repos/{QUEUE}/issues/{issue["number"]}/comments?per_page=100&page={cp}')
                match = next(((c, repo) for c in reversed(comments or [])
                              if (repo := approved_repo(c, owner_id))), None)
                if match:
                    break
                if len(comments or []) < 100:
                    break
            if not match:
                continue
            comment, name = match
            repo, _ = api.get('/repos/' + name)
            if (not repo or repo.get('private') or repo.get('archived')
                    or repo.get('full_name', '').casefold() != name.casefold()):
                continue
            register(state, repo)
            row = state['repos'].get(str(repo['id']))
            if row is None:
                continue
            row['last'] = 0
            row.pop('etag', None)
            row.pop('docDiscoveryOnly', None)
            imported[str(issue['number'])] = {'repositoryId': repo['id'], 'approvalId': comment['id']}
            total += 1
            if total >= limit:
                return total
        if len(issues) < 100:
            break
    return total


def main():
    import bot
    existing = bot.seeds

    def seeds(api, state):
        existing(api, state)
        try:
            added = pull(api, state, bot.register)
        except (OSError, ValueError, KeyError, TypeError, bot.Stop) as exc:
            print(f'Community queue unavailable ({type(exc).__name__}); continuing the standard scan.')
        else:
            print(f'Community repositories queued: {added}')

    bot.seeds = seeds
    bot.main()


if __name__ == '__main__':
    main()
