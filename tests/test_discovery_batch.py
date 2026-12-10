import copy
import unittest
from discovery_batch import names, merge_public, verify_candidate


def app(package, repo, signed=True, role='optional'):
    return {'package': package, 'repository': repo, 'versionCode': 9, 'releaseTag': 'v1',
            'shizukuRole': role, 'apk': {
                'signatureStatus': 'verified' if signed else 'unavailable',
                'signerSha256Set': ['a' * 64]}}


class GitHub:
    def __init__(self, private=False):
        self.private = private

    def get(self, path):
        return {'id': 2, 'full_name': path.removeprefix('/repos/'), 'private': self.private}, None


class DiscoveryBatchTest(unittest.TestCase):
    def test_batch_inputs_are_bounded(self):
        self.assertEqual(names('JingMatrix/LSPatch,jingmatrix/lspatch'), ('JingMatrix/LSPatch',))
        for raw in ('', 'a/..', 'a/repo,$oops', ','.join(f'a/n{i}' for i in range(13))):
            with self.assertRaises(ValueError):
                names(raw)

    def test_new_app_is_staged_only_when_eligible(self):
        original = {'repo': {'name': 'example/old'}, 'apps': [app('dev.old.app', 'example/old')]}
        current = {'repos': {'1': copy.deepcopy(original)}}
        output = [app('dev.old.app', 'JingMatrix/LSPatch'),
                  app('dev.new.app', 'JingMatrix/LSPatch'),
                  app('dev.unsigned.app', 'JingMatrix/LSPatch', False),
                  app('dev.unclear.app', 'JingMatrix/LSPatch', True, 'unknown')]

        def scan(api, row, limit, stamp):
            row['apps'] = output
            return 'indexed'

        seen = {'dev.old.app'}
        self.assertEqual(verify_candidate(GitHub(), current, 'JingMatrix/LSPatch', seen, 123, scan), 'accepted')
        self.assertEqual(current['repos']['1'], original)
        self.assertEqual([x['package'] for x in current['repos']['2']['apps']], ['dev.new.app'])
        self.assertEqual(verify_candidate(GitHub(True), current, 'private/repo', seen, 124, scan),
                         'not_public_or_moved')

    def test_catalog_merge_is_append_only_and_keeps_providers(self):
        existing = app('dev.old.app', 'example/old')
        before = {'apps': [existing], 'providers': [{'name':'old-provider'}], 'generatedAt': 'yesterday'}
        other = app('dev.other.app','third/party')
        new = app('dev.new.app','JingMatrix/LSPatch')
        replaced = app('dev.old.app','JingMatrix/LSPatch')
        after, count = merge_public(before, {'apps':[other,replaced,new], 'generatedAt':'today'},
                                    {'jingmatrix/lspatch'})
        self.assertEqual(count,1)
        self.assertEqual(after['apps'],[existing,new])
        self.assertEqual(after['providers'],before['providers'])
        self.assertEqual(after['generatedAt'],'today')
