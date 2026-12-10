import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bot
import review_context as rc
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'site'))
from pending_roles import add_pending_section

P='com.example.app'
R='demo/project'
BASIC={'package':P,'asset':'app.apk','reason':'Static evidence or role needs review','releaseTag':'v1',
       'releaseUrl':f'https://github.com/{R}/releases/tag/v1','evidence':{'dexComplete':True,'dexCalls':['Lapp/A;->private']}}
ROW={'repo':{'name':R,'branch':'main','pushed':'2026-12-03','description':'Uses Shizuku for automation','license':'MIT'},
     'sourceSha':'1'*40,'source':{},'reviews':[BASIC], 'submission':{'package':P,'evidence':'private comment','shizuku_usage':'Explanation submitted to the catalog'}}

class ReviewContextTest(unittest.TestCase):
    def test_package_matching_and_readme(self):
        d=json.dumps([{'package_name': P,'shizuku_usage':'Plain developer wording','open_source':False},
                      {'package_name':'com.example.other','shizuku_usage':'Not for this package'}])
        note=rc.matching_notes(d,{P})[P]
        self.assertEqual(note['developer'],'Plain developer wording')
        self.assertIs(note['publisherClosed'],True)
        self.assertEqual(rc.matching_notes(json.dumps({'package_name':P,'packageName':'com.other.app','shizuku_usage':'mismatch'}),{P}),{})
        self.assertEqual(rc.readme_excerpt('~~~md\nShizuku is used to enable a sample inside the fence.\n~~~'), '')
        self.assertIn('feature',rc.readme_excerpt('The app uses Shizuku for an optional feature.'))

    def test_labels_and_no_role_promotions(self):
        from copy import deepcopy
        row=deepcopy(ROW)
        api=SimpleNamespace(check=lambda:None, get=lambda path:({'topics':['shizuku','else']},None),
                            raw=lambda url:json.dumps({'package_name':P,'shizuku_usage':'Use Shizuku for export','open_source':False}) if url.endswith('shizu_store.json') else 'Shizuku is used for a feature in the official documentation.')
        bot.refresh_review_context(api,[row])
        report=bot.review_report_row(row)
        self.assertNotIn('apps',row)
        context=report['entries'][0]['usageNotes']
        self.assertEqual(context['community'],'Explanation submitted to the catalog')
        self.assertEqual(context['topics'],['shizuku'])
        self.assertEqual(context['sourceStatus'],'no_source_found')
        disallowed=dict(BASIC,package='com.example.rejected',evidence={'apkManifest':['ShizukuProvider'],'dexComplete':True,'dexCalls':[]})
        report['entries'].append(disallowed)
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'review.json'
            out.write_text(json.dumps({'repositories':[report]}))
            marker='<script type="application/json" id="cfPendingData"></script>'
            page=add_pending_section(marker,out,[])
        payload=json.loads(re.search(r'id="cfPendingData">(.*?)</script>',page,re.S)[1])
        apps=payload['apps']
        self.assertEqual([x['package'] for x in apps],[P])
        self.assertEqual(apps[0]['shizukuRole'],'unclassified')
        notes=apps[0]['usageNotes']
        for key in ('developer','community','readme','description','topics','publisherClosed'):
            self.assertTrue(notes[key])
        for text in ('private comment','Lapp/A','com.example.rejected'):
            self.assertNotIn(text,page)
