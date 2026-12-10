import hashlib
import json
import unittest
from email.message import Message
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import bot
from artwork import ARTWORK_REV

ART=next(iter(json.loads((Path(__file__).resolve().parents[1]/'artwork-seeds.json').read_text()).values()))['icon']


class Response(BytesIO):
    def __init__(self,mime,raw=b''):
        super().__init__(raw)
        self.headers=Message()
        self.headers['Content-Type']=mime


class TestConservativeIconRepair(unittest.TestCase):
    def test_broken_cached_url_can_be_repaired_without_release_lookup(self):
        content=b'APK fixture'
        sha=hashlib.sha256(content).hexdigest()
        url='https://raw.githubusercontent.com/test/tool/main/icon.png'
        package='com.example.test'
        app={'package':package,'icon':url,'apk':{'id':14,'size':len(content),'sha256':sha,
             'download':'https://github.com/test/tool/releases/download/v1/app.apk'}}
        row={'repo':{'name':'test/tool'},'apps':[app],
             'binaryCache':{'14':{'package':package,'sha256':sha,'artworkRev':ARTWORK_REV-1}}}
        class API:
            events=[]
            def check(self):pass
            def open(self,url):
                self.events.append('icon link')
                return Response('text/html',b'<html>not an image</html>')
            def download(self,url,path,limit):
                self.events.append('icon-only APK fetch')
                path.write_bytes(content)
                return sha
        api=API()
        bot.refresh_icon_sources(api,[row],700000)
        self.assertIs(app['iconSourceRejected'],True)
        bot.refresh_icon_sources(api,[row],700001)
        with patch.object(bot,'inspect',return_value={'package':package,'embeddedIcon':ART}) as analyze:
            self.assertEqual(bot.refresh_missing_artwork(api,[row]),1)
            self.assertEqual(bot.refresh_missing_artwork(api,[row]),0)
            self.assertEqual(analyze.call_args.args[0],'icon')
            analyze.assert_called_once()
        self.assertEqual(app['embeddedIcon'],ART)
        self.assertEqual(row['binaryCache']['14']['artworkRev'],ARTWORK_REV)
        self.assertEqual(api.events,['icon link','icon-only APK fetch'])
