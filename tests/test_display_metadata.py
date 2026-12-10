import json
import re
import unittest
from pathlib import Path
from urllib.parse import urlparse

import bot
from test_catalog import INFO, PKG


class DisplayMetadataTest(unittest.TestCase):
    def test_refresh_existing_app_from_preferred_sources_without_an_apk(self):
        repo=dict(INFO)
        app={'name':'Long headline from README','icon':None,'package':PKG,
             'releaseTag':'v1','shizukuRole':'optional','sources':{'name':'README'},
             'apk':{'id':5,'sha256':'unchanged'},'versionCode':'9'}
        row={'repo':repo,'apps':[app],'sourceRef':'v1','sourceSha':'b'*40,
             'source':{'metadata_paths':['fastlane/metadata/android/en-US/full_description.txt']}}
        class Fake:
            urls=[]
            def check(self):pass
            def raw(self,url):
                self.urls.append(url)
                path=urlparse(url).path
                if path.endswith('/main/shizu_store.json'):
                    return json.dumps({'package_name':PKG,'app_name':'Publisher name','icon_url':'assets/app.png'})
                if path.endswith('/shizu_store.json'):
                    return json.dumps({'package_name':'org.wrong.app','name':'Not our app','detailed_description':'Wrong package'})
                if path.endswith('full_description.txt'):
                    return 'Full description from Fastlane'
                if path.endswith('README.md'):
                    return '# Old fallback headline\n\nA longer release overview from README.\n'
                return ''
            def download(self,*args):
                raise AssertionError('Display-only refresh must not download an APK')
        fake=Fake()
        self.assertEqual(bot.refresh_cached_display(fake,[row]),1)
        self.assertEqual(bot.refresh_cached_display(fake,[row]),0)
        self.assertEqual(app['name'],'Publisher name')
        self.assertEqual(app['icon'],'https://raw.githubusercontent.com/test/tool/main/assets/app.png')
        self.assertEqual(app['longDescription'],'Full description from Fastlane')
        self.assertEqual(app['sources']['longDescription'],'Fastlane')
        self.assertEqual((app['shizukuRole'],app['versionCode'],app['apk']['id']),('optional','9',5))
        repo['pushed']='2026-12-04T13:00:00Z'
        self.assertEqual(bot.refresh_cached_display(fake,[row]),1)

    def test_missing_cells_fall_through_independently_without_replacing_publisher_data(self):
        repo=dict(INFO)
        src={'metadata_paths':[
            'fastlane/metadata/android/en-US/full_description.txt',
            'fastlane/metadata/android/fr-FR/full_description.txt',
            'fastlane/metadata/android/en-US/images/phoneScreenshots/01.png',
            'fastlane/metadata/android/fr-FR/images/phoneScreenshots/01.png']}
        class Fake:
            def raw(self,url):
                path=urlparse(url).path
                if path.endswith('/main/shizu_store.json'):
                    return json.dumps({'package_name':PKG,'app_name':'Publisher name','category':'  '})
                if path.endswith('/v1/shizu_store.json'):
                    return json.dumps({'package_name':PKG,'category':'Tools'})
                if path.endswith('/fr-FR/full_description.txt'):
                    return 'Description from the non-empty locale'
                return ''
        data,_,_,_,_=bot.metadata(Fake(),repo,'v1',PKG,src)
        self.assertEqual(data['name'],'Publisher name')
        self.assertEqual(data['category'],'Tools')
        self.assertEqual(data['longDescription'],'Description from the non-empty locale')
        self.assertEqual(data['sources']['longDescription'],'Fastlane')
        self.assertEqual(data['sources']['screenshots'],'Fastlane')
        self.assertEqual(len(data['screenshots']),1)
        self.assertIn('/en-US/',data['screenshots'][0])
        src['modules']={'a':{'ids':[PKG]},'b':{'ids':['org.example.other']}}
        data,_,_,_,_=bot.metadata(Fake(),repo,'v1',PKG,src)
        self.assertNotIn('screenshots',data)

    def test_developer_profile_reads_only_the_exact_package_and_filters_public_fields(self):
        repo=dict(INFO)
        class Fake:
            def raw(self,url):
                if url.endswith('/main/shizu_store.json'):
                    return json.dumps({'package_name':PKG,'developer':{
                        'name':'Publisher name','website':'https://example.org',
                        'banner_url':'assets/developer.png','email':'hello@example.org',
                        'socials':{'github':'@publisher','x':'https://fake.org/account'}}})
                if url.endswith('/v1/shizu_store.json'):
                    return json.dumps({'package_name':'org.wrong.app','developer':{'portfolio':'https://wrong.org'}})
                return ''
        data,_,_,_,_=bot.metadata(Fake(),repo,'v1',PKG,{})
        profile=data['developerProfile']
        self.assertEqual(profile['name'],'Publisher name')
        self.assertTrue(profile['banner_url'].endswith('/main/assets/developer.png'))
        self.assertEqual(profile['email'],'hello@example.org')
        self.assertEqual(profile['socials'],{'github':'https://github.com/publisher'})
        self.assertNotIn('portfolio',profile)
        wrong,_,_,_,_=bot.metadata(Fake(),repo,'v1','org.other.app',{})
        self.assertNotIn('developerProfile',wrong)

    def test_pending_metadata_uses_the_same_refresh(self):
        row={'repo':dict(INFO),'apps':[],'sourceRef':'v1','sourceSha':'b'*40,
             'source':{'metadata_paths':['fastlane/metadata/android/en-US/title.txt']},
             'reviews':[{'package':PKG,'releaseTag':'v1','evidence':{'dexComplete':True,'dexCalls':['Lx;->a']}}]}
        class ReadOnly:
            def check(self):pass
            def raw(self,url):
                return 'Store title' if url.endswith('/title.txt') else ''
        self.assertEqual(bot.refresh_cached_display(ReadOnly(),[row]),1)
        self.assertEqual(bot.review_card(row,row['reviews'][0])['name'],'Store title')
        self.assertEqual(row['apps'],[])

    def test_allow_data_only_in_image_policy_and_trim_fallback_names(self):
        page=(Path(__file__).resolve().parents[1]/'site'/'index.html').read_text()
        policy=re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"',page).group(1)
        tokens=dict((x[0],x[1:]) for sep in policy.split(';') if (x:=sep.split()))
        self.assertEqual(tokens['img-src'],["'self'",'https:','data:'])
        self.assertNotIn('data:',tokens['script-src'])
        self.assertEqual(bot.readme_name('Appndroid Store (`v2.0.0`)'),'Appndroid Store')
        self.assertEqual(bot.readme_name('Drawix Pro - Screen Annotation & Drawing Tool'),'Drawix Pro')
