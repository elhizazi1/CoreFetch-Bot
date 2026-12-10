import importlib.util
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

from apk_artwork import icon_from_apk, vector_png, framework_colour
from artwork import embedded_icon


@unittest.skipUnless(importlib.util.find_spec('androguard') and importlib.util.find_spec('PIL'),
                     'APK artwork dependencies unavailable')
class LauncherArtworkTests(unittest.TestCase):
    def test_round_icon_fallback_does_not_guess_random_files(self):
        from PIL import Image
        n='{http://schemas.android.com/apk/res/android}'
        root=ET.Element('manifest');app=ET.SubElement(root,'application')
        app.set(n+'icon','res/missing.png')
        app.set(n+'roundIcon','res/round.png')
        class Release:
            def get_android_manifest_xml(self): return root
            def get_android_resources(self): return None
            def get_app_icon(self,max_dpi=65535): return 'res/missing.png'
        with tempfile.TemporaryDirectory() as t:
            dst=Path(t)/'release.apk'
            buf=BytesIO(); Image.new('RGBA',(96,96),'#1144dd').save(buf,'PNG')
            with zipfile.ZipFile(dst,'w') as z:
                z.writestr('res/round.png',buf.getvalue())
                z.writestr('res/unrelated_banner.png',buf.getvalue())
            icon=embedded_icon(icon_from_apk(dst,Release()))
            self.assertTrue(icon)
            app.attrib.pop(n+'roundIcon')
            self.assertIsNone(icon_from_apk(dst,Release()))


    @unittest.skipUnless(importlib.util.find_spec('cairosvg'),'vector renderer unavailable')
    def test_vector_can_use_official_radial_gradient(self):
        from PIL import Image
        n='{http://schemas.android.com/apk/res/android}'
        vector=ET.Element('vector',{n+'viewportWidth':'108',n+'viewportHeight':'108'})
        ET.SubElement(vector,'path',{n+'pathData':'M0,0h108v108h-108z',n+'fillColor':'@7F010000'})
        gradient=ET.Element('gradient',{n+'type':'1',n+'gradientRadius':'60',n+'startColor':'#ffffffff',
                                        n+'endColor':'#ff000000',n+'centerX':'54',n+'centerY':'54'})
        output=vector_png(vector,side=96,resolve_paint=lambda x: gradient if x=='@7F010000' else x)
        with Image.open(BytesIO(output)) as png:
            self.assertGreater(png.getpixel((48,48))[0],png.getpixel((2,2))[0])
        self.assertEqual(framework_colour('@android:0106000C'),'#ff000000')
        self.assertEqual(framework_colour('@android:color/transparent'),'#00000000')
        self.assertIsNone(framework_colour('@android:01060000'))
