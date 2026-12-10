import json
import unittest
from usage_scope import addon_feature,publisher_scope
from publisher_role import declared_profiles

PACKAGE='com.example.app'
DOC="""# App
The base app edits files.
## Add-ons
Each add-on is off until you turn it on.
| Add-on | What it does | Android | iOS |
|---|---|---|---|
| Phone Use | Opens apps | Through the [Shizuku](https://shizuku.rikka.app) app | Standard tools |
## Install
See the release.
"""

class UsageScopeTest(unittest.TestCase):
    def test_same_feature_alternative_is_not_app_scope(self):
        p={'scope':'additional_feature','feature':'Permission management',
           'core_works_without_shizuku':True,'same_feature_alternatives':['Root']}
        self.assertEqual(publisher_scope(p),{'role':'secondary','scope':'additional_feature',
                         'feature':'Permission management','alternatives':['root']})
        self.assertEqual(publisher_scope(dict(p,scope='core',required=False))['role'],'optional')
        self.assertEqual(publisher_scope(dict(p,scope='core',required=True)),{})
        self.assertEqual(publisher_scope(dict(p,same_feature_alternatives=['termux'])),{})

    def test_only_unambiguous_release_docs(self):
        self.assertEqual(addon_feature(DOC),'Phone Use')
        self.assertEqual(addon_feature(DOC.replace('off until you turn it on','available')),'')
        self.assertEqual(addon_feature(DOC.replace('The base app edits files.','The base app requires Shizuku.')),'')
        self.assertEqual(addon_feature(DOC.replace('Through the [Shizuku]','Without [Shizuku]')),'')
        self.assertEqual(addon_feature(DOC.replace('| Through the [Shizuku](https://shizuku.rikka.app) app | Standard tools |',
                                                  '| Standard tools | Through the [Shizuku](https://shizuku.rikka.app) app |')),'')

    def test_publisher_core_statement_reclassifies_legacy_optional(self):
        bullet='- **Optional integrations:** Shizuku and Dhizuku can provide additional capabilities where supported.'
        doc={'package_name':PACKAGE,'requires_shizuku':False,'detailed_description':bullet}
        self.assertEqual(declared_profiles(json.dumps(doc))[PACKAGE]['role'],'optional')
        doc['detailed_description']+='\nExample does not require Shizuku for its basic editing experience.'
        self.assertEqual(declared_profiles(json.dumps(doc))[PACKAGE]['role'],'secondary')
        doc['shizuku_usage_profile']={'scope':'core','feature':'base feature','required':False,'same_feature_alternatives':['root']}
        self.assertEqual(declared_profiles(json.dumps(doc))[PACKAGE]['role'],'optional')
        doc['shizuku_role']='secondary'
        self.assertNotIn(PACKAGE,declared_profiles(json.dumps(doc)))
