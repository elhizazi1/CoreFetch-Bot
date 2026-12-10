import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urlparse
import zipfile

import bot
from test_catalog import INFO, PKG


class FastlaneDescriptionTest(unittest.TestCase):
    def test_source_archive_is_reused_without_remote_description_reads(self):
        paths = [
            'fastlane/metadata/android/en-US/full_description.txt',
            'fastlane/metadata/android/fr-FR/full_description.txt',
            'fastlane/metadata/android/fr-FR/short_description.txt',
            'fastlane/metadata/android/de/full_description.txt',
            '../bad/full_description.txt',
        ]
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'source.zip'
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
                z.writestr(f'project/{paths[0]}', 'English base')
                z.writestr(f'project/{paths[1]}', '\ufeffDescription française')
                z.writestr(f'project/{paths[2]}', 'Résumé')
                z.writestr(f'project/{paths[3]}', 'X' * 12001)
                z.writestr(f'project/{paths[4]}', 'unexpected')
                z.writestr('project/secret/full_description.txt', 'outside inspected entries')
            extracted = bot.fastlane_archive_text(archive, paths)
        self.assertEqual(set(extracted), set(paths[:3]))

        class Fake:
            def raw(self, url):
                if not url.endswith('/shizu_store.json'):
                    raise AssertionError('Archive-backed metadata must not use raw network reads')
                return json.dumps({
                    'package_name': PKG,
                    'short_description': 'Explicit publisher summary',
                    'locales': {'fr': {'short_description': 'Résumé éditeur'}},
                })

        docs, *_ = bot.metadata(Fake(), dict(INFO), 'v1', PKG, {
            'metadata_paths': paths, 'fastlane_text': extracted,
        })
        self.assertEqual(docs['shortDescription'], 'Explicit publisher summary')
        self.assertEqual(docs['publisherDetails']['fr']['short_description'], 'Résumé éditeur')
        self.assertEqual(docs['longDescription'], 'English base')
        self.assertEqual(docs['fastlaneDescriptions'], {
            'en-us': {'longDescription': 'English base'},
            'fr-fr': {'longDescription': 'Description française'},
        })

    def test_multi_package_requires_matching_scope_and_normalizes_language(self):
        paths = [
            'fastlane/metadata/android/en-US/full_description.txt',
            'unrelated/fastlane/metadata/android/ar/full_description.txt',
            'app/fastlane/metadata/android/ar/full_description.txt',
            f'metadata/{PKG}/zh_CN/full_description.txt',
            'metadata/org.other.app/fr/full_description.txt',
        ]
        modules = {'app': {'ids': [PKG]}, 'unrelated': {'ids': ['org.other.app']}}
        seen = []
        result = bot.fastlane_descriptions(paths, PKG, modules, set(), lambda p: seen.append(p) or 'Description')
        self.assertEqual(set(seen), {paths[2], paths[3]})
        self.assertEqual(set(result), {'ar', 'zh-cn'})

    def test_old_cached_records_are_backfilled_gradually_and_reused(self):
        rows = []
        path = 'fastlane/metadata/android/fr-FR/full_description.txt'
        for i in range(5):
            repo = {**INFO, 'name': f'test/tool{i}'}
            rows.append({'repo': repo,
                         'apps': [{'package': PKG, 'releaseTag': 'v1', 'shizukuRole': 'optional'}],
                         'sourceRef': 'v1', 'sourceSha': 'b' * 40,
                         'source': {'metadata_paths': [path]},
                         'displayRefresh': {PKG: {'key': [5, repo['name'], repo['branch'], repo['pushed'], 'v1', 'b' * 40]}}})

        class Network:
            def __init__(self):
                self.description_calls = []
            def check(self):
                pass
            def raw(self, url):
                if urlparse(url).path.endswith('/' + path):
                    self.description_calls.append(url)
                    return 'Description française'
                return ''
            def download(self, *_):
                raise AssertionError('Display backfill must not download an APK or archive')

        api = Network()
        self.assertEqual(bot.refresh_cached_display(api, rows), 4)
        self.assertEqual(len(api.description_calls), 4)
        self.assertEqual(bot.refresh_cached_display(api, rows), 1)
        self.assertEqual(bot.refresh_cached_display(api, rows), 0)
        self.assertEqual(len(api.description_calls), 5)
        for row in rows:
            self.assertEqual(row['apps'][0]['fastlaneDescriptions'], {
                'fr-fr': {'longDescription': 'Description française'},
            })
            self.assertEqual(row['apps'][0]['shizukuRole'], 'optional')
