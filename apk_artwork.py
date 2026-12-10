"""Decode bounded launcher artwork from Release APKs without executing them."""
import base64
from io import BytesIO
import re
import zipfile

from artwork import MAX_ICON_BYTES

_NS='{http://schemas.android.com/apk/res/android}'
_RASTER=('.png','.webp','.jpg','.jpeg')
_PATH=re.compile(r'[MmLlHhVvCcSsQqTtAaZz0-9eE+.,\- \t\r\n]+')
_NUM=re.compile(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)')
# Stable public Android framework colors, not the device's current theme.
_FRAMEWORK_COLOR={
    '0106000b':'#ffffffff','0106000c':'#ff000000','0106000d':'#00000000',
    'color/white':'#ffffffff','color/black':'#ff000000','color/transparent':'#00000000',
}


def framework_colour(value):
    if not isinstance(value,str) or not value.startswith('@'):
        return None
    key=value[1:].lower()
    if key.startswith('android:'):
        key=key[8:]
    return _FRAMEWORK_COLOR.get(key)



def value(el,name):
    return el.get(_NS+name)


def num(el,name,default):
    raw=value(el,name)
    if raw is None:
        return default
    if not _NUM.fullmatch(raw) or abs(float(raw))>10000:
        raise ValueError('Unsupported vector number')
    return float(raw)


def colour(raw):
    if raw is None:
        return 'none',1
    if not re.fullmatch(r'#[0-9a-fA-F]{3,8}',raw) or len(raw) not in (4,5,7,9):
        raise ValueError('Unsupported Android vector paint')
    digits=raw[1:]
    if len(digits) in (3,4):
        digits=''.join(c*2 for c in digits)
    return '#'+digits[-6:], int(digits[:2],16)/255 if len(digits)==8 else 1


def vector_png(root, side=192, resolve_paint=lambda x:x):
    import cairosvg
    if root.tag!='vector':
        raise ValueError('Unsupported drawable XML')
    width=num(root,'viewportWidth',0)
    height=num(root,'viewportHeight',0)
    if not (0<width<=2048 and 0<height<=2048 and .8<=width/height<=1.25):
        raise ValueError('Not a square launcher vector')
    if value(root,'tint'):
        raise ValueError('Theme-dependent vector')
    remaining=128
    length=0
    defs=[]
    def paint(raw):
        resolved=resolve_paint(raw)
        if not hasattr(resolved,'tag'):
            return colour(resolved)
        if resolved.tag!='gradient' or len(defs)>=16:
            raise ValueError('Unsupported paint')
        kind=value(resolved,'type')
        if kind in (None,'0','linear'):
            tag='linearGradient'
            attrs=f'x1="{num(resolved,"startX",0)}" y1="{num(resolved,"startY",0)}" x2="{num(resolved,"endX",width)}" y2="{num(resolved,"endY",0)}"'
        elif kind in ('1','radial'):
            radius=num(resolved,'gradientRadius',0)
            if radius<=0:
                raise ValueError('Invalid gradient radius')
            tag='radialGradient'
            attrs=f'cx="{num(resolved,"centerX",width/2)}" cy="{num(resolved,"centerY",height/2)}" r="{radius}"'
        else:
            raise ValueError('Unsupported gradient')
        children=list(resolved)
        if children:
            if len(children)>12 or any(x.tag!='item' for x in children):
                raise ValueError('Invalid gradient stops')
            stops=[(num(x,'offset',-1),value(x,'color')) for x in children]
        else:
            stops=[(0,value(resolved,'startColor')),(1,value(resolved,'endColor'))]
            if middle:=value(resolved,'centerColor'):
                stops.insert(1,(.5,middle))
        if len(stops)<2 or any(not 0<=offset<=1 or not raw for offset,raw in stops):
            raise ValueError('Incomplete gradient')
        chunks=[]
        for offset,raw in stops:
            c,a=colour(resolve_paint(raw))
            chunks.append(f'<stop offset="{offset}" stop-color="{c}" stop-opacity="{a}"/>')
        gid='cfgradient'+str(len(defs))
        defs.append(f'<{tag} id="{gid}" gradientUnits="userSpaceOnUse" {attrs}>{"".join(chunks)}</{tag}>')
        return 'url(#'+gid+')',1
    def render(el,depth):
        nonlocal remaining,length
        remaining-=1
        if depth>8 or remaining<0:
            raise ValueError('Too much vector artwork')
        if el.tag=='group':
            x,y=num(el,'translateX',0),num(el,'translateY',0)
            px,py=num(el,'pivotX',0),num(el,'pivotY',0)
            sx,sy=num(el,'scaleX',1),num(el,'scaleY',1)
            rotation=num(el,'rotation',0)
            return (f'<g transform="translate({x+px} {y+py}) rotate({rotation}) scale({sx} {sy}) translate({-px} {-py})">'
                    +''.join(render(c,depth+1) for c in el)+'</g>')
        path=value(el,'pathData') or ''
        length+=len(path)
        if el.tag!='path' or len(el) or not path or not _PATH.fullmatch(path) or length>45000:
            raise ValueError('Unsupported vector path')
        fill,fa=paint(value(el,'fillColor')); stroke,sa=paint(value(el,'strokeColor'))
        linecap={'1':'round','2':'square','round':'round','square':'square'}.get(value(el,'strokeLineCap'),'butt')
        linejoin={'1':'round','2':'bevel','round':'round','bevel':'bevel'}.get(value(el,'strokeLineJoin'),'miter')
        rule='evenodd' if value(el,'fillType') in ('1','evenOdd') else 'nonzero'
        return (f'<path d="{path}" fill="{fill}" fill-opacity="{fa*num(el,"fillAlpha",1)}" fill-rule="{rule}" '
                f'stroke="{stroke}" stroke-opacity="{sa*num(el,"strokeAlpha",1)}" stroke-width="{num(el,"strokeWidth",0)}" '
                f'stroke-linecap="{linecap}" stroke-linejoin="{linejoin}"/>')
    body=''.join(render(c,0) for c in root)
    if not body:
        raise ValueError('Empty vector')
    svg=f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}"><defs>{"".join(defs)}</defs>{body}</svg>'
    # The generated SVG contains validated numbers, path commands and colours only.
    return cairosvg.svg2png(bytestring=svg.encode(),output_width=side,output_height=side,unsafe=False)


def icon_from_apk(path, apk=None):
    from androguard.core.apk import APK
    from androguard.core.axml import AXMLPrinter
    from loguru import logger
    from PIL import Image
    logger.disable('androguard')
    try:
        a=apk or APK(path,skip_analysis=False)
        resources=a.get_android_resources()
        manifest=a.get_android_manifest_xml()
        application=manifest.find('application') if manifest is not None else None
        manifest_refs=[]
        if application is not None:
            manifest_refs=[value(application,'icon'),value(application,'roundIcon')]
        with zipfile.ZipFile(path) as archive:
            names=archive.NameToInfo
            def resolve_paint(ref,depth=0):
                fixed=framework_colour(ref)
                if fixed:
                    return fixed
                if depth<4 and resources and isinstance(ref,str) and re.fullmatch(r'@[0-9A-Fa-f]{8}',ref):
                    for _,entry in (resources.get_resolved_res_configs(int(ref[1:],16)) or [])[:8]:
                        candidate=resolve_paint(entry,depth+1)
                        if (isinstance(candidate,str) and candidate.startswith('#')) or getattr(candidate,'tag',None)=='gradient':
                            return candidate
                if isinstance(ref,str) and ref.startswith('res/') and ref.endswith('.xml') and ref in names and names[ref].file_size<=180_000:
                    tree=AXMLPrinter(archive.read(ref)).get_xml_obj()
                    if tree is not None and tree.tag=='gradient':
                        return tree
                return ref
            def read_drawable(ref,depth=0):
                if not isinstance(ref,str) or depth>5:
                    return None
                ref=framework_colour(ref) or ref
                if ref.startswith('#'):
                    c,alpha=colour(ref)
                    return Image.new('RGBA',(192,192),c+f'{round(alpha*255):02x}')
                if resources and re.fullmatch(r'@[0-9A-Fa-f]{8}',ref):
                    options=resources.get_resolved_res_configs(int(ref[1:],16)) or []
                    for cfg,v in sorted(options,key=lambda entry:entry[0].get_density(),reverse=True)[:8]:
                        try:
                            im=read_drawable(v,depth+1)
                        except (ValueError,OSError,TypeError,RecursionError):
                            continue
                        if im is not None:
                            return im
                    return None
                if ref not in names or not ref.startswith('res/') or names[ref].file_size>1_000_000:
                    return None
                if ref.lower().endswith(_RASTER):
                    with Image.open(BytesIO(archive.read(ref))) as im:
                        if im.format not in {'PNG','WEBP','JPEG'} or not (8<=im.width<=1024 and 8<=im.height<=1024 and .8<=im.width/im.height<=1.25):
                            return None
                        return im.convert('RGBA')
                if not ref.lower().endswith('.xml') or names[ref].file_size>180_000:
                    return None
                tree=AXMLPrinter(archive.read(ref)).get_xml_obj()
                return render_tree(tree,depth)

            def render_tree(tree,depth):
                if tree is None or depth>5:
                    return None
                if tree.tag=='vector':
                    with Image.open(BytesIO(vector_png(tree,resolve_paint=resolve_paint))) as im:
                        return im.convert('RGBA')
                if tree.tag=='color':
                    raw=(tree.text or '').strip()
                    return read_drawable(raw,depth+1) if raw.startswith('#') else None
                if tree.tag=='shape' and value(tree,'shape') in (None,'0','rectangle') and len(tree)==1 and tree[0].tag=='solid':
                    raw=resolve_paint(value(tree[0],'color'))
                    return read_drawable(raw,depth+1) if isinstance(raw,str) and raw.startswith('#') else None
                if tree.tag=='bitmap':
                    return read_drawable(value(tree,'src'),depth+1)
                def layer_drawable(item):
                    ref=value(item,'drawable')
                    if ref:
                        return read_drawable(ref,depth+1)
                    return render_tree(item[0],depth+1) if len(item)==1 else None
                if tree.tag=='layer-list':
                    if not (1<=len(tree)<=6):
                        return None
                    layers=[]
                    for item in tree:
                        if item.tag!='item' or any(value(item,k) not in (None,'0','0dip','0.000000dip') for k in ('left','right','top','bottom','width','height')):
                            return None
                        im=layer_drawable(item)
                        if im is None:
                            return None
                        layers.append(im.resize((192,192),Image.Resampling.LANCZOS))
                    base=layers[0]
                    for top in layers[1:]:
                        base=Image.alpha_composite(base,top)
                    return base
                if tree.tag!='adaptive-icon':
                    return None
                layers=[]
                for layer in ('background','foreground'):
                    item=tree.find(layer)
                    if item is None:
                        return None
                    im=layer_drawable(item)
                    if im is None:
                        return None
                    layers.append(im.resize((192,192),Image.Resampling.LANCZOS))
                return Image.alpha_composite(*layers).crop((32,32,160,160))

            # Legacy mipmap icons generally come with Android's finished mask.
            refs=[]
            for density in (640,480,320,240,160,120,65535):
                try:
                    ref=a.get_app_icon(max_dpi=density)
                except (ValueError,OSError,TypeError):
                    continue
                if isinstance(ref,str) and ref not in refs:
                    refs.append(ref)
            for ref in (*refs,*[m for m in manifest_refs if m not in refs]):
                try:
                    im=read_drawable(ref)
                    if im is None or not im.getbbox():
                        continue
                    im.thumbnail((176,176),Image.Resampling.LANCZOS)
                    for quality in (88,78,65,50):
                        out=BytesIO()
                        im.save(out,'WEBP',quality=quality,method=4)
                        raw=out.getvalue()
                        if len(raw)<=MAX_ICON_BYTES:
                            return 'data:image/webp;base64,'+base64.b64encode(raw).decode('ascii')
                except (ValueError,OSError,TypeError,RecursionError):
                    continue
    except (OSError,ValueError,zipfile.BadZipFile):
        pass
    return None


def standalone_icon(path):
    from androguard.core.apk import APK
    from loguru import logger
    logger.disable('androguard')
    with zipfile.ZipFile(path) as z:
        if len(z.infolist())>30000 or sum(x.file_size for x in z.infolist())>700*1024**2:
            return {}
    app=APK(path,skip_analysis=False)
    return {'package':app.get_package(),'embeddedIcon':icon_from_apk(path,app)}
