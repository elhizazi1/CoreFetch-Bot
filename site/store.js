'use strict';
(async()=>{
const locale=await languageStartup;
if(!locale){
  finishMarketLoading();
  document.getElementById('empty').hidden=true;
  document.getElementById(marketOnHttp?'localeFailure':'previewFailure').hidden=false;
  return;
}
const detailPage=document.body.dataset.page==='details';
const {language,messages}=locale,rtl=language==='ar',forward=rtl?-1:1;
const t=(key,values={})=>String(Object.hasOwn(messages,key)?messages[key]:key)
  .replace(/\{(\w+)\}/g,(match,name)=>Object.hasOwn(values,name)?String(values[name]):match);
const plurals=new Intl.PluralRules(language);
const tn=(key,n)=>{
  const variant=key+'_'+plurals.select(n);
  return t(Object.hasOwn(messages,variant)?variant:key,{count:count.format(n)});
};
document.documentElement.lang=language==='zh'?'zh-Hans':language;
document.documentElement.dir=rtl?'rtl':'ltr';
for(const element of document.querySelectorAll('[data-i18n]'))element.textContent=t(element.dataset.i18n);
for(const attr of ['aria-label','aria-roledescription','placeholder','title','content']){
  const key='data-i18n-'+attr;
  for(const element of document.querySelectorAll('['+key+']'))element.setAttribute(attr,t(element.getAttribute(key)));
}
const preferences=document.getElementById('preferences'),languageSelect=document.getElementById('languageSelect'),themeSelect=document.getElementById('themeSelect');
if(preferences&&languageSelect&&themeSelect){
languageSelect.value=language;
languageSelect.addEventListener('change',()=>{
  const url=new URL(location.href);
  url.searchParams.set('lang',languageSelect.value);
  location.assign(url);
});
themeSelect.value=preferredMarketTheme();
themeSelect.addEventListener('change',()=>{
  applyMarketTheme(themeSelect.value);
  try{localStorage.setItem('cfTheme',themeSelect.value);}catch{}
});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change',()=>{
  if(themeSelect.value==='system')applyMarketTheme('system');
});
document.addEventListener('click',event=>{
  if(preferences.open&&!preferences.contains(event.target))preferences.open=false;
});
preferences.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&preferences.open){
    event.preventDefault();event.stopPropagation();
    preferences.open=false;preferences.querySelector('summary').focus();
  }
});
}else{
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change',()=>applyMarketTheme(preferredMarketTheme()));
  const back=document.getElementById('detailBack');
  if(back&&new URLSearchParams(location.search).has('lang'))back.href='/?lang='+language;
}
const nextArrow=rtl?'‹':'›',prevArrow=rtl?'›':'‹';
if(!detailPage){
  document.getElementById('providerNext').textContent=nextArrow;
  document.getElementById('providerPrev').textContent=prevArrow;
}
const by=id=>document.getElementById(id);
const labelRole={mandatory:t('roleRequired'),optional:t('roleOptional'),secondary:t('roleExtra'),unclassified:t('roleUnverified')};
const labelSource={open_source:t('sourceOpen'),no_source_found:t('sourcePrivate'),source_available:t('sourceAvailable'),source_unverified:t('sourceUnverified')};
const str=x=>typeof x==='string'?x.trim():'';
const clean=x=>{x=str(x);if(/<[a-z!\/][^>]*>|&(?:[a-z]+|#\d+);/i.test(x)){const t=x.replace(/<br\s*\/?>|<\/(p|div|li|h\d|blockquote)>/gi,'\n').replace(/<li[^>]*>/gi,'• ');x=new DOMParser().parseFromString(t,'text/html').body.textContent||'';}
  return x.replace(/!\[[^\]]*\]\([^)]*\)/g,'').replace(/\[([^\]]+)\]\([^)]*\)/g,'$1').replace(/`+/g,'').replace(/\*\*/g,'').replace(/^[ \t]*#{1,6}[ \t]*/gm,'').replace(/\n{3,}/g,'\n\n').trim();};
const junk=t=>!t||/[├└│┬]|^[|\\\/]/.test(t);
const shortOf=(a,readLong)=>{const s=clean(a.shortDescription);return !junk(s)?s:(readLong().split(/\n+/).map(v=>v.trim()).find(v=>v.length>12&&!junk(v))||'');};
const rec=x=>x&&typeof x==='object'&&!Array.isArray(x)?x:{};
const has=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const bytes=x=>Number.isFinite(x)&&x>0?x:0;
const detailRoot=by('detail');
const detailReloadKey='cfDetailReloadScroll';
let reloadScroll=null;
try {
  if(performance.getEntriesByType('navigation')[0]?.type==='reload'){
    reloadScroll=JSON.parse(sessionStorage.getItem(detailReloadKey)||'null');
  }
  sessionStorage.removeItem(detailReloadKey);
}catch{}
addEventListener('pagehide',()=>{
  if(!detailPage||detailRoot.hidden)return;
  try{sessionStorage.setItem(detailReloadKey,JSON.stringify({url:location.href,top:window.scrollY}));}catch{}
});
const count=new Intl.NumberFormat(language),collator=new Intl.Collator(language,{numeric:true,sensitivity:'base'});
const stamp=new Intl.DateTimeFormat(language,{dateStyle:'medium'});
let catalog=null,pendingCatalog=[],betaCatalog=[],statusCatalog=[],providerCatalog=[],limit=24,generationTime=null,roleFilter='';
const roleButtons=Array.from(by('roleFilters')?.querySelectorAll('[data-role]')||[]);
function setRole(value){
  roleFilter=value;
  for(const b of roleButtons)b.setAttribute('aria-pressed',String(b.dataset.role===value));
}
function el(tag,cls,txt){const x=document.createElement(tag);if(cls)x.className=cls;if(txt!=null)x.textContent=txt;return x;}
function glyph(key){const x=document.createElementNS('http://www.w3.org/2000/svg','svg'),u=document.createElementNS(x.namespaceURI,'use');x.setAttribute('class','glyph');x.setAttribute('aria-hidden','true');u.setAttribute('href','#i-'+key);x.append(u);return x;}
function https(value,allow){try{const u=new URL(str(value));if(u.protocol==='https:'&&!u.username&&!u.password&&(!allow||allow.has(u.host)))return u.href;}catch{}return '';}
const releaseHosts=new Set(['github.com','objects.githubusercontent.com','release-assets.githubusercontent.com']);
function ghRelease(v){return https(v,releaseHosts);}
function playListing(value){
  const o=rec(value),packageName=str(o.package);
  if(!/^[A-Za-z][A-Za-z0-9_]*(?:[.][A-Za-z][A-Za-z0-9_]*)+$/.test(packageName))return null;
  const uri=https(o.url,new Set(['play.google.com']));
  if(!uri)return null;
  const u=new URL(uri);
  if(u.pathname!=='/store/apps/details'||u.search!=='?id='+packageName||u.hash)return null;
  return {url:uri,package:packageName,label:clean(o.label).slice(0,90)||t('playEdition')};
}
const providerKey=a=>JSON.stringify([a.repo.toLowerCase(),a.pk]);
const providerLabel=a=>a.providerKind==='official'?t('providerOfficial'):t('providerAlternative');
function izLink(value,pk,file){const h=https(value,new Set(['apt.izzysoft.de']));if(!h)return '';const u=new URL(h);const p='/fdroid/repo/'+pk+'_';return !u.search&&!u.hash&&(file?u.pathname.startsWith(p)&&/^[0-9]+[.]apk$/.test(u.pathname.slice(p.length)):u.pathname==='/fdroid/index/apk/'+pk)?h:'';}
function fdLink(value,pk,file){const h=https(value,new Set(['f-droid.org']));if(!h)return '';const u=new URL(h);return !u.search&&!u.hash&&(file?u.pathname.startsWith('/repo/'+pk+'_')&&/^[0-9]+[.]apk$/.test(u.pathname.slice(7+pk.length)):u.pathname==='/packages/'+pk+'/')?h:'';}
function note(s,kind=''){const n=by('status');n.textContent=s;n.className='status '+kind;}
function size(n){return n>=1048576?(n/1048576).toFixed(1)+' MB':n>0?(n/1024).toFixed(0)+' KB':'';}
function time(t){return Number.isFinite(t)?stamp.format(t):'';}
function hue(s){let n=29;for(const c of s)n=(Math.imul(n,31)+c.codePointAt(0))|0;return Math.abs(n)%360;}
const CATS=[['adb',t('categoryAdb'),/\badb\b|terminal|\bshell\b|logcat|termux|console|command/],['system',t('categorySystem'),/freez|debloat|\bdisable|uninstall|app manager|permission|\broot\b|tweak|tuner|system|package/],['custom',t('categoryCustom'),/theme|launcher|\bicons?\b|\bfont|wallpaper|customi|material|dark mode|gesture|navigation|status ?bar|overlay|\bui\b/],['net',t('categoryNetwork'),/\bdns\b|\bvpn\b|wi-?fi|network|proxy|firewall|hotspot|bluetooth|tether|internet/],['media',t('categoryMedia'),/audio|music|sound|equalizer|video|camera|screen ?record|screenshot|player|media|volume|haptic/],['game',t('categoryGames'),/\bgame|controller|gamepad|keymap|remap|macro|auto ?click|clicker|touch|keyboard/],['files',t('categoryFiles'),/\bfiles?\b|storage|backup|\bsync|transfer|explorer/],['inst',t('categoryInstall'),/install|\bstore\b|updater|obtainium|sideload/],['power',t('categoryPower'),/battery|\bpower|doze|performance|boost|refresh rate|display|brightness/],['misc',t('categoryMisc'),/$^/]];
const CATL={...Object.fromEntries(CATS.map(c=>[c[0],c[1]])),pending:t('categoryPending'),beta:t('categoryBeta'),status:t('categoryWaiting'),recent:t('categoryRecent'),light:t('categoryLight'),open:t('categoryOpen')};
const cats=o=>{const r=CATS.filter(c=>c[2].test(o.search)).map(c=>c[0]);return r.length?r:['misc'];};
function signerSet(v){return v.signatureStatus==='verified'&&Array.isArray(v.signerSha256Set)?[...new Set(v.signerSha256Set.filter(x=>/^[a-f0-9]{64}$/.test(x)))].sort().join(','):'';}
function distributionOption(v,pk){
  const a=rec(v),asset=rec(a.apk),fd=a.distribution==='fdroid',iz=a.distribution==='izzy';
  if(!fd&&!iz)return null;
  const url=fd?fdLink(asset.download,pk,true):izLink(asset.download,pk,true);
  return url?{url,name:fd?'F-Droid':'IzzyOnDroid',version:str(a.versionName)||str(asset.versionName),certificate:signerSet(asset)}:null;
}
function storeText(raw){
  const curated=rec(raw.storeCopy);
  if(!Object.keys(curated).length)return raw;
  const row={...raw};
  for(const field of ['shortDescription','longDescription','providerNote']){
    const key=curated[field];
    if(typeof key==='string'&&(key==='appOpsSummary'||key.startsWith('provider.'))&&Object.hasOwn(messages,key))row[field]=t(key);
  }
  return row;
}
function catalogCount(value){return Number.isSafeInteger(value)&&value>=0?value:null;}
function adapt(x){
  const raw=rec(x),pk=str(raw.package);if(!pk)return null;
  const a=storeText(raw);
  const apt=rec(a.apk), providedRole=str(a.shizukuRole),providedSource=str(a.sourceType);
  const fd=a.distribution==='fdroid',iz=a.distribution==='izzy',play=playListing(a.googlePlay),playOnly=a.distribution==='google_play'&&!!play,n=str(a.name)||pk,role=has(labelRole,providedRole)?providedRole:'unclassified',source=has(labelSource,providedSource)?providedSource:'source_unverified';
  let long,short,log;
  const o={pk,n,role,source,fd,iz,play,playOnly,beta:a.betaRelease===true,statusOnly:a.statusOnly===true,awaitingStable:a.awaitingStable===true,publisherMetadataDeclared:a.publisherMetadataDeclared===true,providerKind:['official','fork'].includes(a.providerKind)?a.providerKind:'',providerNote:clean(a.providerNote).slice(0,300),providerPublisher:str(a.providerPublisher),providerChannel:a.providerChannel==='rc'?t('releaseCandidate'):'',providerReleaseSize:bytes(a.providerReleaseSize),pendingReview:a.pendingReview===true,usageNotes:rec(a.usageNotes),otherReviewReleases:Array.isArray(a.otherReviewReleases)?a.otherReviewReleases.slice(0,20).map(rec):[],roleSource:['publisher','release_docs'].includes(a.roleSource)?a.roleSource:'',usageScope:rec(a.shizukuUsageScope),publisherMetadataMatched:a.publisherMetadataMatched===true,hue:hue(pk),get short(){return short??=shortOf(a,()=>o.long);},get long(){return long??=clean(a.longDescription);},get log(){return log??=clean(a.changelog);},repo:str(a.repository),
    version:str(a.versionName)||str(a.version)||str(a.releaseTag),tag:str(a.releaseTag),license:str(a.license),code:['string','number'].includes(typeof a.versionCode)?String(a.versionCode):'',
    downloadReview:a.downloadReview===true,certificate:signerSet(apt),otherDistributions:!playOnly&&Array.isArray(a.otherDistributions)?a.otherDistributions.slice(0,2).map(v=>distributionOption(v,pk)).filter(Boolean):[],
    stars:catalogCount(a.githubStars??a.stargazers_count),
    downloads:!fd&&!iz&&!playOnly?catalogCount(apt.downloadCount??apt.download_count):null,
    apkName:str(apt.name),category:str(a.category),time:Date.parse(str(a.publishedAt)),apk:playOnly?'':iz?izLink(apt.download,pk,true):fd?fdLink(apt.download,pk,true):ghRelease(apt.download),release:playOnly?'':iz?izLink(a.releaseUrl,pk,false):fd?fdLink(a.releaseUrl,pk,false):ghRelease(a.releaseUrl),size:bytes(apt.size),
    banner:artworkURL(a.banner),icon:artworkURL(a.icon),embeddedIcon:embeddedArtwork(a.embeddedIcon),shots:Array.isArray(a.screenshots)?a.screenshots.slice(0,12).map(v=>https(v)).filter(Boolean):[],
    variants:!playOnly&&Array.isArray(a.variants)?a.variants.slice(0,40).map(rec).filter(v=>ghRelease(v.download)):[],
    search:[n,pk,playOnly?'Google Play':iz?'IzzyOnDroid':fd?'F-Droid':'GitHub',play&&'Google Play '+play.package+' '+play.label,a.repository,a.category,a.shortDescription,apt.name].map(str).join(' ').toLocaleLowerCase()};o.cats=cats(o);return o;
}
const editionLabels={tv:'Android TV',phone:t('phoneEdition'),mobile:t('phoneEdition'),play:t('playVariant'),github:t('githubVariant'),fdroid:t('fdroidVariant'),foss:t('fossVariant'),rustore:t('rustoreVariant')};
const pulseEditions=Object.freeze({
  'com.umutk.pulse':'main',
  'com.umutk.pulse.ai':'pulse-ai',
  'com.umutk.pulse.blackout':'pulse-blackout'
});
function pulseEdition(a){
  if(a.repo.toLowerCase()!=='xumutkx/pulse'||!a.certificate)return '';
  if(has(pulseEditions,a.pk))return pulseEditions[a.pk];
  // New modules must be upstream assets with an exact package/filename pairing.
  const m=a.pk.match(/^com\.umutk\.pulse\.([a-z][a-z0-9]{0,31})$/);
  if(!m||/^(?:test|debug|unsigned|nightly|snapshot)$/.test(m[1])||!a.tag)return '';
  const filename=new RegExp('^Pulse-'+m[1]+'-[0-9]+(?:[.][0-9]+){1,5}[.]apk$','i');
  if(!filename.test(a.apkName))return '';
  const expected='https://github.com/xumutkx/pulse/releases/download/'+a.tag+'/'+a.apkName;
  return a.apk.toLowerCase()===expected.toLowerCase()?'pulse-'+m[1]:'';

}
function packageEdition(a){
  const m=a.pk.match(/^(.*\..+)\.([a-z]+)$/);
  return m&&has(editionLabels,m[2])?{base:m[1],suffix:m[2]}:{base:a.pk,suffix:''};
}
function titleFamily(a){
  return a.n.normalize('NFKC').toLowerCase().replace(/[\s\[\]():_–—-]+/g,' ').trim()
    .replace(/ (?:android tv|smart tv|tv|phone|mobile|google play|play|git ?hub|f droid|fdroid|foss|rustore)$/,'').trim();
}
function groupProjects(rows){
  const groups=new Map();
  const pulseAnchors=new Set(rows.filter(a=>pulseEdition(a)==='main').map(a=>a.certificate));
  for(const a of rows){
    const repo=a.repo.toLowerCase(), ed=packageEdition(a), title=titleFamily(a);
    const pulse=pulseEdition(a);
    const key=pulse&&pulseAnchors.has(a.certificate)?JSON.stringify([repo,'verified-pulse-family',a.certificate]):
      /^[a-z0-9-]+\/[a-z0-9_.-]+$/.test(repo)&&!repo.endsWith('/.')&&!repo.endsWith('/..')&&title
      ?JSON.stringify([repo,ed.base,title]):Symbol();
    if(!groups.has(key))groups.set(key,[]);
    groups.get(key).push(a);
  }
  return [...groups.values()].map(builds=>{
    const rank=a=>({'':0,phone:1,mobile:1,github:2,tv:4}[packageEdition(a).suffix]??3);
    const pulseRank=a=>({'main':0,'pulse-ai':1,'pulse-blackout':2}[pulseEdition(a)]??3);
    builds.sort((a,b)=>pulseRank(a)-pulseRank(b)||rank(a)-rank(b)||collator.compare(a.pk,b.pk));
    return {primary:builds[0],builds};
  });
}
function editionLabel(a){
  const e=packageEdition(a);
  if(e.suffix)return editionLabels[e.suffix];
  const file=a.apkName.toLowerCase(),pulse=pulseEdition(a);
  if(pulse==='pulse-ai')return t('aiVariant');
  if(pulse==='pulse-blackout')return t('blackoutVariant');
  if(pulse.startsWith('pulse-')){
    const module=pulse.slice(6);
    return module[0].toUpperCase()+module.slice(1)+t('standaloneSuffix');
  }
  if(pulse==='main'&&/(?:^|[-_.])32bit(?:[-_.]|$)/.test(file))return t('main32Edition');
  if(/(?:^|[-_.])(?:phone|mobile)(?:[-_.]|$)/.test(file))return t('phoneEdition');
  if(/(?:^|[-_.])github(?:[-_.]|$)/.test(file))return t('githubVariant');
  return t('mainEdition');
}
function matchProject(project,role,source,publisher,terms,lic,cat){
  const eligible=project.builds.filter(a=>(!role||a.role===role)&&(!source||(source==='google_play'?!!a.play:a.source===source))&&(!publisher||a.publisherMetadataMatched||a.publisherMetadataDeclared)&&(!lic||(a.license||'—')===lic)&&(!cat||a.cats.includes(cat)));
  return eligible.find(a=>terms.every(t=>a.search.includes(t)))||null;
}
function artworkURL(value){const url=https(value);if(!url)return '';const u=new URL(url),host=u.hostname.toLowerCase();
  if(/(?:^|\.)(shields\.io|badgen\.net|badge\.fury\.io|badgesize\.io)$/.test(host)||/(?:^|\/)badge(?:[./_-]|$)/i.test(u.pathname))return '';return url;}
function embeddedArtwork(value){const s=str(value);return s.length<=16406&&/^data:image\/webp;base64,UklGR[A-Za-z0-9+/]+={0,2}$/.test(s)?s:'';}
function attachAppIcon(container,a,priority=false){const candidates=[...new Set([a.icon,a.embeddedIcon].filter(Boolean))];
  function next(){const url=candidates.shift();if(!url)return;const img=el('img','loading-artwork');img.alt='';img.loading=priority?'eager':'lazy';img.decoding='async';img.referrerPolicy='no-referrer';
    function fail(){img.remove();next();}
    img.addEventListener('error',fail,{once:true});
    img.addEventListener('load',()=>{const r=img.naturalWidth/img.naturalHeight;if(img.naturalWidth<24||r<.72||r>1.38){fail();return;}img.classList.remove('loading-artwork');},{once:true});
    img.src=url;container.append(img);}
  next();}
function image(url,alt=''){if(!url)return null;const x=el('img');x.alt=alt;x.referrerPolicy='no-referrer';x.loading='lazy';x.decoding='async';x.addEventListener('error',()=>x.remove(),{once:true});x.src=url;return x;}
function cover(a){const c=el('div','cover');c.style.setProperty('--h',a.hue);const x=image(a.banner);if(x)c.append(x);return c;}
function appIcon(a,priority=false){
  const icon=el('span','app-icon');
  icon.setAttribute('aria-hidden','true');icon.style.setProperty('--h',a.hue);icon.append(glyph('store'));attachAppIcon(icon,a,priority);
  return icon;
}
function identity(a,modal=false){
  const row=el('div','identity'),icon=appIcon(a,modal),texts=el('div','name-block'),name=el(modal?'h1':'h3','name',a.n),pk=el('bdi','package',a.pk);
  if(modal)name.id='detailTitle';name.dir='auto';pk.dir='ltr';pk.title=a.pk;texts.append(name,pk);row.append(icon,texts);return row;
}
function roleText(a){return a.role==='optional'&&a.usageScope.scope==='core'&&Array.isArray(a.usageScope.alternatives)&&a.usageScope.alternatives.length?t('alternative'):labelRole[a.role];}
function publisherBadge(a){
  if(!a.publisherMetadataMatched&&!a.publisherMetadataDeclared)return null;
  const b=el('span','badge publisher-metadata',a.publisherMetadataMatched?t('publisherVerified'):t('publisherDeclared'));
  b.title=a.publisherMetadataMatched?t('publisherVerifiedNote'):t('publisherDeclaredNote');
  return b;
}
function badges(a){const w=el('div','badges');w.append(a.providerKind?el('span','badge publisher-metadata',providerLabel(a)):el('span','badge '+a.role,roleText(a)),el('span','badge '+a.source,labelSource[a.source]));if(a.play&&!a.beta)w.prepend(el('span','badge publisher-metadata','Google Play'));if(a.beta)w.prepend(el('span','badge beta','Beta'));if(a.iz)w.prepend(el('span','badge publisher-metadata','IzzyOnDroid'));if(a.fd)w.prepend(el('span','badge publisher-metadata','F-Droid'));if(a.statusOnly)w.replaceChildren(el('span','badge awaiting',t('noDownload')));
const pb=publisherBadge(a);if(pb)w.append(pb);if(a.category)w.append(el('span','badge',a.category));return w;}
function button(text,cb,cls='btn'){const b=el('button',cls,text);b.type='button';b.addEventListener('click',cb);return b;}
function link(text,url,cls='btn',download=false){const a=el('a',cls);a.href=url;a.rel='noopener noreferrer';a.target='_blank';if(download)a.append(glyph('arrow'));a.append(document.createTextNode(text));return a;}
function makeCard(a,builds){const article=el('article','card'),body=el('div','card-body'),foot=el('div','card-bottom'),line=el('p','desc',a.short||a.long||t('noDescription'));
  line.dir='auto';const v=[a.version,size(a.size)].filter(Boolean).join(' · ');const ver=el('span','version',v||'—');ver.title=v;
  const b=el('a','btn',builds.length>1?t('editionsAndDetails'):t('details'));b.href=detailAddress(a);b.setAttribute('aria-label',(builds.length>1?t('editionsDetailsPrefix'):t('detailsPrefix'))+a.n);foot.append(ver,b);
  const labels=badges(a);
  if(builds.length>1)labels.append(el('span','badge edition-count',tn('editionCount',builds.length)));
  body.append(identity(a),labels,line,foot);article.append(cover(a),body);return article;
}
function section(parent,title,text){if(!text)return;const d=el('details','sec'),p=el('p','',text);p.dir='auto';d.open=true;d.append(el('summary','',title),p);if(text.length>420){p.classList.add('clamp');const b=button(t('readMore'),()=>{b.textContent=p.classList.toggle('clamp')?t('readMore'):t('readLess');},'btn subtle');d.append(b);}parent.append(d);}
function showReviewNotice(box,a){
  const e=a.usageNotes, scans=Array.isArray(e.scan)?e.scan.filter(x=>['APK','release_source','سورس الإصدار'].includes(x)).map(x=>x==='APK'?x:t('releaseSource')):[];
  const notice=el('p','pending-notice');notice.append(el('strong','',t('verifiedUseUnclearRole')));
  if(scans.length)notice.append(document.createTextNode(t('scanFoundPrefix')+scans.join(t('scanConjunction'))+'.'));
  box.append(notice);
  if(e.publisherClosed===true||e.sourceStatus==='no_source_found'){
    box.append(el('p','mt',e.publisherClosed===true?t('closedStatement'):t('noMatchingSource')));
  }
  const details=el('details','sec'),summary=el('summary','',t('howUsesShizuku'));details.append(summary);let found=false;
  for(const [key,label] of [['developer',t('developerStatement')],['community',t('communityInput')],['readme',t('releaseDocs')],['description',t('repositoryDescription')]]){
    if(!str(e[key]))continue; found=true;const p=el('p','',clean(e[key]));p.dir='auto';details.append(el('strong','',label),p);
    if(key==='readme'&&/^[a-f0-9]{40}$/.test(str(e.readmeCommit))&&/^[A-Za-z0-9-]+\/[A-Za-z0-9_.-]+$/.test(a.repo)&&!a.repo.endsWith('/.')&&!a.repo.endsWith('/..'))
      details.append(link(t('openDocs'),'https://github.com/'+a.repo+'/blob/'+e.readmeCommit+'/README.md','btn subtle'));
  }
  if(!found)details.append(el('p','',t('noUsageDescription')));
  const ts=Array.isArray(e.topics)?e.topics.filter(v=>['shizuku','shizucorefetch','shizuku-android'].includes(v)):[];
  if(ts.length){const q=el('bdi','',ts.join(' · '));details.append(el('p','',t('topicsDiscoveryOnly')),q);}
  box.append(details);
}
function betaDownload(url,id,channel='Beta'){
  const gate=el('div','beta-confirm'),controls=el('div','beta-confirm-buttons');
  const title=el('h3','',t('confirmBeta')),info=el('p','',t('betaConfirmationNote'));
  gate.id=id;gate.hidden=true;title.id=id+'-title';title.tabIndex=-1;
  gate.setAttribute('role','group');gate.setAttribute('aria-labelledby',title.id);
  const entry=button(t('downloadPrefix')+channel,()=>{gate.hidden=false;entry.setAttribute('aria-expanded','true');title.focus();},'btn primary');
  entry.setAttribute('aria-controls',id);entry.setAttribute('aria-expanded','false');
  const cancel=button(t('cancel'),()=>{gate.hidden=true;entry.setAttribute('aria-expanded','false');entry.focus();});
  controls.append(cancel,link(t('yesBetaDownload'),url,'btn primary',true));gate.append(title,info,controls);
  return {entry,gate};
}
function detailMetrics(a){
  const metrics=el('dl','detail-metrics');
  const metricsData=[
    ['detail-star',t('detailStars'),a.stars==null?'':count.format(a.stars)],
    ['arrow',t('detailDownloads'),a.downloads==null?'':count.format(a.downloads)],
    ['detail-file',t('apkSize'),size(a.size)],
    ['detail-version',t('release'),a.version]
  ];
  for(const [symbol,label,value] of metricsData){
    if(!value)continue;
    const item=el('div','detail-metric'),term=el('dt','',label),data=el('dd','');
    data.append(glyph(symbol),el('bdi','',value));
    item.append(term,data);metrics.append(item);
  }
  return metrics;
}
function androidPackageId(id){
  return typeof id==='string'&&id.length<=255&&/^[A-Za-z][A-Za-z0-9_]*(?:[.][A-Za-z][A-Za-z0-9_]*)+$/.test(id);
}
function detailAddress(app){
  const url=new URL('/details',location.origin);
  url.searchParams.set('id',app.pk);
  if(app.beta)url.searchParams.set('edition','beta');
  const lang=new URLSearchParams(location.search).get('lang');
  if(lang===language)url.searchParams.set('lang',lang);
  return url;
}
function isAndroidTouchDevice(platform,ua,touchPoints){
  if(!Number.isFinite(touchPoints)||touchPoints<1)return false;
  if(platform&&/^(windows|macos|mac os|chrome os|cros|ios)$/i.test(platform.trim()))return false;
  if(platform&&/^android$/i.test(platform.trim()))return true;
  return /\bandroid\b/i.test(ua)&&!/Windows NT|Macintosh|CrOS/i.test(ua);
}
function setNativeLink(app){
  if(!detailPage)return;
  const bar=by('openNativeBar'),anchor=by('openNativeLink'),hint=by('openNativeHint');
  bar.hidden=true;hint.hidden=true;anchor.removeAttribute('href');
  const ua=navigator.userAgent||'',platform=navigator.userAgentData?.platform||'';
  if(!androidPackageId(app?.pk)||location.origin!=='https://corefetch.siwane.xyz'||!isAndroidTouchDevice(platform,ua,navigator.maxTouchPoints))return;
  const web=detailAddress(app);web.searchParams.set('open','unavailable');
  const native=new URL('/app/open',location.origin);native.search=web.search;native.searchParams.delete('open');
  // Chrome's explicit, user-clicked handoff works independently of app-link verification.
  // Browsers that do not advertise Chromium use the standard Android App Link instead.
  anchor.href=/Chrome|Chromium/i.test(ua)
    ?'intent://'+native.host+native.pathname+native.search+
      '#Intent;scheme=https;package=xyz.siwane.shizucorefetch;S.browser_fallback_url='+encodeURIComponent(web.href)+';end'
    :native.href;
  hint.hidden=new URLSearchParams(location.search).get('open')!=='unavailable';
  bar.hidden=false;
}
function openDetail(a,builds=[a],fromPicker=false){
  if(!detailPage){location.assign(detailAddress(a));return;}
  const box=by('detailBody'),labels=badges(a);
  if(cardPlatforms(a).includes('github'))labels.prepend(el('span','badge detail-github','GitHub'));
  labels.classList.add('detail-badges');
  box.replaceChildren(identity(a,true),labels);
  if(a.awaitingStable)box.append(el('p','pending-notice',a.statusOnly?t('onlyExperimentalUnverified'):t('noStablePublished')));
  if(a.beta)box.append(el('p','pending-notice',t('betaDetailNote')));
  if(!a.icon&&!a.embeddedIcon)box.append(el('p','mt',t('originalIconUnavailable')));
  if(a.providerKind)box.append(el('p','pending-notice',a.providerNote||t('providerCompatibility')));
  else if(a.pendingReview)showReviewNotice(box,a);
  if(a.roleSource==='publisher')box.append(el('p','mt',t('roleFromPublisher')));
  if(a.roleSource==='release_docs')box.append(el('p','mt',t('roleFromRelease')));
  if(a.usageScope.scope==='additional_feature'||a.usageScope.scope==='core'){
    const labels={root:'Root',adb:'ADB',dhizuku:'Dhizuku',accessibility:'Accessibility',standard:t('standardMode')};
    const name=str(a.usageScope.feature),alts=Array.isArray(a.usageScope.alternatives)?a.usageScope.alternatives.filter(k=>has(labels,k)).map(k=>labels[k]):[];
    let scope=a.usageScope.scope==='additional_feature'?t('coreWithoutShizuku'):t('usageCore');
    if(name)scope+=t('featurePrefix')+name+'.';
    if(alts.length)scope+=t('alternativesPrefix')+alts.join(t('listSeparator'))+'.';
    box.append(el('p','pending-notice',scope));
    const commit=str(a.usageScope.sourceCommit);
    if(/^[a-f0-9]{40}$/.test(commit)&&/^[A-Za-z0-9-]+\/[A-Za-z0-9_.-]+$/.test(a.repo)&&!a.repo.endsWith('/.')&&!a.repo.endsWith('/..'))
      box.append(link(t('featureDocs'),'https://github.com/'+a.repo+'/blob/'+commit+'/README.md','btn subtle'));
  }
  by('detailCover').replaceChildren(cover(a));
  let picker=null;
  if(builds.length>1){
    const wrap=el('label','edition-picker', t('chooseEdition'));
    picker=el('select','',null);picker.id='editionPicker';
    for(const build of builds){
      const opt=el('option','',editionLabel(build)+' · '+build.pk);
      opt.value=build.pk;picker.append(opt);
    }
    picker.value=a.pk;
    picker.addEventListener('change',()=>{
      const selected=builds.find(build=>build.pk===picker.value);
      if(selected)openDetail(selected,builds,true);
    });
    wrap.append(picker);box.append(wrap);
    if(pulseEdition(a))box.append(el('p','mt',t('pulseStandalone')));
  }
  const play=(a.beta||a.statusOnly)?null:(a.play||builds.find(b=>b.play)?.play);
  const links=el('div','actions detail-main-actions'+(play?' has-play':''));
  const sources=el('div','detail-source-links');
  let betaGate=null;
  if(a.apk&&!a.downloadReview&&!a.statusOnly){
    if(a.beta||a.providerChannel){const d=betaDownload(a.apk,'confirm-beta-primary',a.beta?'Beta':'RC');links.append(d.entry);betaGate=d.gate;}
    else links.append(link(t('downloadApk'),a.apk,'btn primary',true));
  }
  if(a.downloadReview)box.append(el('p','pending-notice',t('primaryDownloadHold')));
  else if(a.certificate)box.append(el('p','mt',t('signatureChecked')));
  if(play)links.append(link(t('openPlay'),play.url,a.apk?'btn':'btn primary'));
  if(a.release&&!a.statusOnly)sources.append(link(a.iz?t('izzyPage'):a.fd?t('fdroidPage'):t('viewRelease'),a.release,(a.pendingReview||a.providerKind)&&!a.apk&&!a.play?'btn primary':'btn'));
  // Keep the primary action near the app identity; the beta confirmation remains adjacent.
  if(links.childElementCount){
    for(const b of links.querySelectorAll('.primary'))b.classList.add('action-wide');
    box.append(links);
  }
  if(betaGate)box.append(betaGate);
  if(play){
    const p=el('p','mt',play.label+' · '+(a.playOnly?t('playInstall'):t('playCompatibility')));
    const id=el('bdi','play-identity',play.package);box.append(p,id);
  }
  for(const r of a.beta?[]:a.otherReviewReleases){const u=ghRelease(r.url);if(u)sources.append(link(str(r.label)||t('anotherRelease'),u));}
  if(/^[A-Za-z0-9-]+\/[A-Za-z0-9_.-]+$/.test(a.repo)&&!a.repo.endsWith('/.')&&!a.repo.endsWith('/..'))sources.append(link(t('repository'),'https://github.com/'+a.repo));
  const metrics=detailMetrics(a);
  if(metrics.childElementCount)box.append(metrics);
  section(box,t('aboutApp'),a.long||a.short);
  if(a.shots.length){const strip=el('div','shots');a.shots.forEach((u,i)=>strip.append(image(u,t('screenshotPrefix')+(i+1))));box.append(el('h3','',t('screenshots')),strip);}
  section(box,t('whatsNew'),a.log);
  const facts=el('div','facts');for(const [k,v] of [[a.iz?t('izzyReference'):a.fd?t('fdroidReference'):t('githubTag'),a.tag],[t('reportedSize'),!a.size?size(a.providerReleaseSize):''],[t('developer'),a.providerPublisher],[t('releaseType'),a.providerChannel],[t('file'),a.apkName],['Version Code',a.code],[t('publishedDate'),time(a.time)],[t('license'),a.license]]){
    if(v){const f=el('div','fact');f.append(el('small','',k),el('bdi','',v));facts.append(f);}
  }
  if(facts.childElementCount)box.append(el('h3','',t('detailTechnical')),facts);
  if(a.iz)section(box,t('distribution'),t('izzyDistributionNote'));
  if(a.fd)section(box,t('distribution'),t('fdroidDistributionNote'));
  if(a.variants.length&&(!a.beta||!a.downloadReview)){
    box.append(el('h3','',a.beta?t('otherBetaFiles'):t('otherApkFiles')));
    for(const [i,v] of a.variants.entries()){
      const id=signerSet(v),diff=a.certificate&&id&&a.certificate!==id;
      const row=el('div','variant');
      row.append(el('bdi','',[str(v.name),size(bytes(v.size))].filter(Boolean).join(' · ')));
      if(a.beta){const d=betaDownload(ghRelease(v.download),'confirm-beta-variant-'+i);row.append(d.entry);box.append(row,d.gate);}
      else{row.append(link(t('downloadApk'),ghRelease(v.download)));box.append(row);}
      if(diff)box.append(el('p','mt',t('signatureDiffMainFile')));
    }
  }
  if(a.otherDistributions.length&&!a.beta){
    box.append(el('h3','',t('otherDistributions')));
    for(const v of a.otherDistributions){
      const row=el('div','variant');
      row.append(el('bdi','',[v.name,v.version].filter(Boolean).join(' · ')),link(t('apkFromPrefix')+v.name,v.url));
      box.append(row);
      const msg=a.certificate&&v.certificate
        ?a.certificate===v.certificate?t('signatureMatches'):t('signatureDiffMainEdition')
        :t('signatureUnverified');
      box.append(el('p','mt',msg));
    }
  }
  if(sources.childElementCount){
    const group=el('section','detail-source-group'),heading=el('h3','',t('releaseSource'));
    heading.prepend(glyph('code'));group.append(heading,sources);box.append(group);
  }
  detailRoot.hidden=false;
  document.title=a.n+' · CoreFetch';
  const restore=reloadScroll?.url===location.href&&Number.isFinite(reloadScroll.top)?reloadScroll.top:0;
  reloadScroll=null;
  if(fromPicker){
    history.replaceState(null,'',detailAddress(a));
    picker?.focus({preventScroll:true});
  }else if(restore>0){
    requestAnimationFrame(()=>window.scrollTo(0,restore));
  }
  setNativeLink(a);
}
function empty(title,body,act,handler){by('empty').hidden=false;by('emptyTitle').textContent=title;by('emptyText').textContent=body;const e=by('emptyAction');e.hidden=!act;e.textContent=act||'';e.onclick=handler||null;}
let io=null,current=[],shown=0,view='store',catFilter='';
function activeCategory(section,role,source){
  return section||(role==='unclassified'?'pending':source==='open_source'?'open':'');
}
function selectCategory(key,section,role,source){
  const active=activeCategory(section,role,source);
  if(key==='pending')role='unclassified';
  if(key==='open')source='open_source';
  if(!key&&active==='pending')role='';
  if(!key&&active==='open')source='';
  return {section:key,role,source};
}
function syncCategory(section,role,source){
  if(section==='pending'&&role!=='unclassified'||section==='open'&&source!=='open_source')return '';
  return section;
}
function currentCategory(){return activeCategory(catFilter,roleFilter,by('source').value);}
function resultsText(n){
  const section=currentCategory();
  return (section?CATL[section]+' · ':'')+tn(section==='beta'?'betaCount':section==='status'?'waitingCount':'appCount',n);
}
const HORIZONTAL_PREVIEW=7, GRID_PREVIEW=4, RESULT_ROWS=4;
const MIN_APPS_PER_RAIL=4;
function resultRowCount(total,publisher){
  return total?Math.min(publisher?2:RESULT_ROWS,Math.max(1,Math.floor(total/MIN_APPS_PER_RAIL))):0;
}
function fill(){
  const g=by('cards'),horizontal=view==='store',publisher=by('publisher').value==='matched';
  const rowCount=resultRowCount(current.length,publisher),batch=horizontal?rowCount*HORIZONTAL_PREVIEW:24;
  const end=Math.min(current.length,shown+batch),rows=[];
  if(horizontal){
    if(!g.childElementCount){
      for(let i=0;i<rowCount;i++){
        const row=el('div','result-rail');
        row.tabIndex=0;row.setAttribute('role','region');row.setAttribute('aria-label',t('resultRowPrefix')+count.format(i+1));
        g.append(row);
      }
    }
    rows.push(...g.children);
  }
  const f=document.createDocumentFragment();
  for(let i=shown;i<end;i++){
    const p={primary:current[i].a,builds:current[i].builds};
    const card=view==='list'?lrow(p):pcard(p,i-shown);
    (horizontal?rows[i%rows.length]:f).append(card);
  }
  if(!horizontal)g.append(f);
  shown=end;by('results').textContent=resultsText(current.length);by('more').hidden=shown>=current.length;
}
function setView(v){view=v;for(const [i,k] of [['vStore','store'],['vGrid','grid'],['vList','list']])by(i).setAttribute('aria-pressed',String(k===v));try{localStorage.setItem('cfView',v)}catch{}if(catalog)render();}
function noMotion(){return matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth';}
function openSection(key){
  const next=selectCategory(key,catFilter,roleFilter,by('source').value);
  catFilter=next.section;setRole(next.role);by('source').value=next.source;rerender();
  by('results').focus({preventScroll:true});by('catalog').scrollIntoView({behavior:noMotion(),block:'start'});
}
function browsePanels(view,dirty,hasApps,hasProviders){
  const discovery=view==='store'&&!dirty;
  return {spot:discovery&&hasApps,hero:discovery&&!hasApps,providers:view!=='list'&&hasProviders};
}
function render(){
  if(!catalog)return;
  const q=by('query').value.trim(),terms=q.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const role=roleFilter,source=by('source').value,publisher=by('publisher').value,lic=by('license').value,sort=by('sort').value;
  const section=currentCategory(),categories=sections();
  const chosen=categories.find(x=>x.key===section);
  const dirty=!!(q||role||source||publisher||lic||section||sort!=='recent'),grouped=!dirty&&view!=='list';
  const panels=browsePanels(view,dirty,!!catalog.length,!!providerCatalog.length);
  by('clearQuery').hidden=!by('query').value;by('resetFilters').hidden=!dirty;
  by('shelves').hidden=!grouped;by('advBtn').classList.toggle('on',!!(role||source||publisher||lic||sort!=='recent'));
  const selected=id=>by(id).selectedOptions[0]?.textContent||'';
  const active=[role&&section!=='pending'?labelRole[role]:'',source&&section!=='open'?selected('source'):'',
    publisher?selected('publisher'):'',lic?lic:'',sort!=='recent'?selected('sort'):''].filter(Boolean);
  const summary=by('activeFilters');summary.hidden=!active.length;summary.textContent=active.join(' · ');
  for(const c of by('qn').children)c.setAttribute('aria-pressed',String(c.dataset.k===section));
  if(panels.spot&&!spotlightReady){
    spotlight(shuffledSpotlight(catalog));
    spotlightReady=true;
  }
  by('spot').hidden=!panels.spot;by('heroStatic').hidden=!panels.hero;
  by('providerCarousel').hidden=!panels.providers;
  const g=by('cards');g.hidden=grouped;g.classList.toggle('list',view==='list');
  g.classList.remove('layout-rail');g.classList.toggle('result-rails',view==='store'&&!grouped);
  by('sentinel').hidden=grouped||view==='store';
  for(const k of ['pending','beta','status'])by(k+'Intro').hidden=section!==k;
  const shelfMatches=panels.providers?markProviderMatches(q,terms):0;
  const category=CATS.some(([key])=>key===section)?section:'';
  const includePending=role==='unclassified'&&(category||['open','recent','light'].includes(section));
  const pool=section==='pending'?pendingCatalog:includePending?[...catalog,...pendingCatalog].filter(
    p=>section!=='light'||p.builds.some(a=>a.size>0)):chosen?chosen.items:
    q&&!role&&!section?[...catalog,...pendingCatalog,...betaCatalog,...statusCatalog]:catalog;
  // Home previews already use the grouped sections; don't match/sort the whole list again.
  // In simple view, a search can still find alternatives, as ordinary rows.
  const candidates=view==='list'&&terms.length&&!section?[...pool,...providerCatalog]:pool;
  const result=grouped?[]:candidates.map(project=>({a:matchProject(project,role,source,publisher,terms,lic,category),builds:project.builds})).filter(x=>x.a);
  const alpha=(a,b)=>collator.compare(a.n,b.n)||collator.compare(a.pk,b.pk);
  const order=sort==='name'?alpha:sort==='small'?(a,b)=>(a.size||Infinity)-(b.size||Infinity)||alpha(a,b):(a,b)=>(b.time||0)-(a.time||0)||alpha(a,b);
  if(includePending&&section==='light'&&sort==='recent')result.sort((a,b)=>(a.a.size||Infinity)-(b.a.size||Infinity)||alpha(a.a,b.a));
  else if(!grouped&&(includePending||!chosen||sort!=='recent'))result.sort((a,b)=>order(a.a,b.a));
  if(!grouped&&!result.length&&!shelfMatches)empty(t('noResults'),t('tryFewerFilters'),t('resetFilters'),resetFilters);
  else if(grouped&&!categories.length)empty(t('emptyCatalog'),t('emptyCatalogNote'),'',null);
  else by('empty').hidden=true;
  current=result;shown=0;g.replaceChildren();g.scrollLeft=0;
  if(grouped){
    by('more').hidden=true;by('results').textContent=resultsText(catalog.length);
    by('shelves').replaceChildren(...categories.map(shelf));
  }else fill();
}
let spotTimer=0,spotlightReady=false;
function tile(p){const a=p.primary,b=el('button','tile');b.type='button';b.style.setProperty('--h',a.hue);const t=el('span','t');t.append(el('b','',a.n),el('small','',[a.version,size(a.size)].filter(Boolean).join(' · ')||a.pk));b.append(appIcon(a),t);b.addEventListener('click',()=>openDetail(a,p.builds));return b;}
const meta=(a,withRole=false)=>{const m=el('span','mt'),v=el('bdi','',[a.version,size(a.size||a.providerReleaseSize)].filter(Boolean).join(' · ')||(!a.statusOnly?a.pk:''));v.dir='ltr';m.append(v);if(withRole)m.append(document.createTextNode(' · '+roleText(a)));return m;};
const platformNames={github:'GitHub',fdroid:'F-Droid',play:'Google Play',izzy:'IzzyOnDroid'};
function cardPlatforms(a){
  const git=u=>typeof u==='string'&&/^https:\/\/github\.com\/[^/]+\/[^/]+\/releases\//i.test(u);
  const alt=a.otherDistributions||[];
  const sources=[];
  if(!a.statusOnly&&!a.playOnly&&[a.apk,a.release].some(git))sources.push('github');
  if(a.fd||alt.some(v=>v.name==='F-Droid'))sources.push('fdroid');
  if(a.play)sources.push('play');
  if(a.iz||alt.some(v=>v.name==='IzzyOnDroid'))sources.push('izzy');
  return sources;
}
function summaryBadges(a,builds=[a],{grid=true,shortPending=false}={}){
  const w=el('span','badge-stack'),state=el('span','badge-group'),platforms=el('span','badge-group');
  const put=(text,cls,to=state)=>to.append(el('bdi','badge badge-capsule '+cls,text));
  if(a.providerKind){
    put(providerLabel(a),'publisher-metadata');
    if(a.providerChannel)put('RC','beta');
  }else if(a.statusOnly)put(t('waitingForApk'),'awaiting');
  else if(a.beta)put('Beta','beta');
  else if(shortPending){
    const pill=el('bdi','badge badge-capsule unclassified',t('unverifiedShort'));
    pill.title=roleText(a);pill.setAttribute('aria-label',pill.title);state.append(pill);
  }else put(roleText(a),a.role);
  const pb=publisherBadge(a);if(pb){pb.classList.add('badge-capsule','badge-trust');state.append(pb);}
  if(builds.length>1)put(tn('editionCount',builds.length),'edition-count');
  const available=new Set(builds.flatMap(cardPlatforms));
  for(const [key,label] of Object.entries(platformNames))if(available.has(key))put(label,'badge-platform platform-'+key,platforms);
  const pills=[...state.children,...platforms.children];
  if(pills.length>2){
    if(pb&&a.publisherMetadataMatched){
      const full=pb.textContent;
      pb.textContent=t('verifiedShort');
      pb.setAttribute('aria-label',full);
      pb.title=full+' · '+pb.title;
    }
    if(grid){
      w.classList.add('badge-grid');
      if(pills.length%2)pills.at(-1).classList.add('badge-wide');
    }
  }
  w.append(state,platforms);return w;
}
function lrow(p){
  const a=p.primary,b=el('button','lr'),t=el('span','t');b.type='button';b.style.setProperty('--h',a.hue);
  const nm=el('b','',a.n),ds=el('small','',a.short||a.pk);nm.dir=ds.dir='auto';
  t.append(nm,ds,meta(a),summaryBadges(a,p.builds,{grid:false}));
  b.append(appIcon(a),t);b.setAttribute('aria-label',a.n);b.addEventListener('click',()=>openDetail(a,p.builds));return b;
}
function pcard(p,i){
  const a=p.primary,b=el('button','pc'),n=el('b','',a.n);n.dir='auto';b.type='button';b.style.setProperty('--h',a.hue);b.style.setProperty('--i',Math.min(i,8));
  const pending=a.pendingReview&&a.role==='unclassified'&&!a.beta;
  b.append(appIcon(a),n,meta(a),summaryBadges(a,p.builds,{grid:!pending,shortPending:pending}));
  if(a.awaitingStable&&a.beta)b.append(el('span','card-state',t('noStableApk')));
  b.setAttribute('aria-label',a.n);b.addEventListener('click',()=>openDetail(a,p.builds));return b;
}
function shelf(section){
  const {key,title,items}=section,w=el('section','shelf'),h=el('div','sh'),heading=el('h2','',title),nav=el('div','rn');
  w.dataset.section=key; heading.id='section-'+key;w.setAttribute('aria-labelledby',heading.id);
  heading.append(el('small','',count.format(items.length)));
  const r=el('div','shelf-preview '+(view==='grid'?'section-grid':'rail'));
  if(key==='status'&&items.length===1)r.classList.add('status-preview');
  const more=button(t('showMore'),()=>openSection(key),'btn subtle');more.setAttribute('aria-label',t('showMorePrefix')+title);
  nav.append(more);
  if(view==='store'&&items.length>2&&key!=='status'){
    for(const k of [-1,1]){const b=button(k>0?nextArrow:prevArrow,()=>r.scrollBy({left:forward*k*r.clientWidth*.75,behavior:noMotion()}),'icon-btn rb');b.setAttribute('aria-label',k>0?t('next'):t('previous'));nav.append(b);}
  }
  items.slice(0,view==='store'?HORIZONTAL_PREVIEW:GRID_PREVIEW).forEach((p,i)=>r.append(pcard(p,i)));h.append(heading,nav);w.append(h);
  w.append(r);return w;
}
const SPOT_BATCH=5;
function shuffledSpotlight(projects,random=Math.random){
  const deck=[...projects];
  for(let i=deck.length-1;i>0;i--){
    const j=Math.floor(random()*(i+1));[deck[i],deck[j]]=[deck[j],deck[i]];
  }
  return deck;
}
function spotlightPage(index,total){
  const batch=Math.floor(index/SPOT_BATCH);
  return [index%SPOT_BATCH+1,Math.min(SPOT_BATCH,total-batch*SPOT_BATCH),batch+1,Math.ceil(total/SPOT_BATCH)];
}
function spotlightArtwork(bg,a,builds){
  const candidates=[...new Set([a.banner,...builds.filter(v=>v.pk===a.pk).map(v=>v.banner)].filter(Boolean))];
  function next(){
    const url=candidates.shift();
    if(!url){
      bg.classList.add('feature-fallback');
      bg.replaceChildren(appIcon(a,true));
      return;
    }
    const img=el('img','spot-banner');img.alt='';img.decoding='async';img.loading='eager';img.fetchPriority='high';img.referrerPolicy='no-referrer';
    img.addEventListener('load',()=>bg.classList.add('has-banner'),{once:true});
    img.addEventListener('error',next,{once:true});
    bg.replaceChildren(img);img.src=url;
  }
  next();
}
function spotlight(list){
  const box=by('spot');clearInterval(spotTimer);
  box._clearSpotMotion?.();
  if(!list.length){box.replaceChildren();return;}
  let i=0,paused=false;
  const nav=el('div','spot-nav');nav.setAttribute('role','group');nav.setAttribute('aria-label',t('spotlightNavigation'));
  const indicator=el('bdi','spot-count');indicator.dir='ltr';
  const prev=button(prevArrow,()=>move(-1),'btn subtle'),next=button(nextArrow,()=>move(1),'btn subtle');
  prev.setAttribute('aria-label',t('previousApp'));next.setAttribute('aria-label',t('nextApp'));
  const pause=button('Ⅱ',()=>{paused=!paused;updatePause();arm();},'btn subtle');
  const motion=matchMedia('(prefers-reduced-motion: reduce)');
  const updatePause=()=>{pause.hidden=motion.matches;pause.textContent=paused?'▶':'Ⅱ';pause.setAttribute('aria-label',paused?t('startSpotlight'):t('pauseSpotlight'));pause.setAttribute('aria-pressed',String(paused));};
  nav.append(indicator,prev,next,pause);
  let content=null;
  const show=n=>{
    i=(n+list.length)%list.length;const p=list[i],a=p.primary;
    const wrap=el('div','spot-content'),bg=el('div','spot-bg');bg.style.setProperty('--h',a.hue);
    spotlightArtwork(bg,a,p.builds);
    const body=el('div','spot-body'),ic=appIcon(a,true),st=el('div','st'),d=el('p','',a.short||a.long),h=el('h2','',a.n),m=meta(a,true);
    d.dir=h.dir='auto';st.append(h,d,m);m.classList.add('version');
    const go=button(t('detailAction'),()=>openDetail(a,p.builds),'btn primary');go.prepend(glyph('arrow'));body.append(ic,st,go);
    bg.addEventListener('click',()=>{if(box._m){box._m=false;return;}openDetail(a,p.builds);});
    wrap.append(bg,body);
    if(content)content.replaceWith(wrap);else box.replaceChildren(wrap,nav);
    content=wrap;box.style.setProperty('--h',a.hue);box.dataset.spotPackage=a.pk;
    const [current,limit,page,pages]=spotlightPage(i,list.length);
    indicator.textContent=count.format(current)+' / '+count.format(limit);
    indicator.title=t('spotlightProgress',{group:count.format(page),groups:count.format(pages),app:count.format(i+1),apps:count.format(list.length)});
    indicator.setAttribute('aria-label',indicator.title);
  };
  const arm=()=>{
    clearInterval(spotTimer);
    if(!paused&&list.length>1&&!motion.matches)spotTimer=setInterval(()=>{
      if(!document.hidden&&!box.hidden&&!box.contains(document.activeElement)
          &&!(matchMedia('(hover:hover)').matches&&box.matches(':hover'))){
        const r=box.getBoundingClientRect();if(r.bottom>0&&r.top<innerHeight)show(i+1);
      }
    },7000);
  };
  const move=step=>{show(i+step);arm();};
  let x0=null;
  box.onpointerdown=e=>{x0=e.target.closest('button')?null:e.clientX;};
  box.onpointercancel=()=>{x0=null;};
  box.onpointerup=e=>{if(x0==null)return;const dx=e.clientX-x0;x0=null;
    if(Math.abs(dx)>45){box._m=true;move(dx*forward<0?1:-1);setTimeout(()=>{box._m=false;},300);}
  };
  if(list.length<2){prev.hidden=next.hidden=true;pause.hidden=true;}else updatePause();
  const onMotion=()=>{updatePause();arm();};
  motion.addEventListener('change',onMotion);box._clearSpotMotion=()=>motion.removeEventListener('change',onMotion);
  show(0);arm();
}
let sectionCache=null;
function sections(){
  if(sectionCache)return sectionCache;
  const byTime=(a,b)=>(b.primary.time||0)-(a.primary.time||0);
  const recent=[...catalog].sort(byTime);
  return sectionCache=[
    ['recent',CATL.recent,recent],
    ['light',CATL.light,recent.filter(p=>p.primary.size>0).sort((a,b)=>a.primary.size-b.primary.size)],
    ['open',CATL.open,recent.filter(p=>p.builds.some(a=>a.source==='open_source'))],
    ...CATS.map(([key,title])=>[key,title,recent.filter(p=>p.builds.some(a=>a.cats.includes(key)))]),
    ['status',CATL.status,statusCatalog],
    ['pending',t('pendingHeading'),pendingCatalog],
    ['beta',t('betaHeading'),[...betaCatalog].sort(byTime)]
  ].filter(([key,title,items])=>items.length).map(([key,title,items])=>({key,title,items}));
}
const providerMotion=matchMedia('(prefers-reduced-motion: reduce)');
const PROVIDER_DELAY=5500;
let providerTimer=0,providerAt=0,providerElapsed=0,providerClock=0,providerManualUntil=0,providerScrollTimer=0,providerScrollLock=0,providerVisible=true,providerPaused=false,providerDirection=1;
const providerRail=by('providerTrack');
function showProvider(at,move=false,smooth=true){
  const cards=[...providerRail.children];
  if(!cards.length)return;
  providerAt=Math.max(0,Math.min(cards.length-1,at));
  providerElapsed=0;
  for(const [i,card] of cards.entries()){
    card.setAttribute('aria-current',String(i===providerAt));card.style.setProperty('--cf-ring','0%');
  }
  by('providerCounter').textContent=count.format(providerAt+1)+' / '+count.format(cards.length);
  by('providerPrev').disabled=providerAt===0;
  by('providerNext').disabled=providerAt===cards.length-1;
  if(move){
    const item=cards[providerAt], rail=providerRail.getBoundingClientRect();
    // Normalize the signed horizontal position before clamping either direction.
    const max=Math.max(0,providerRail.scrollWidth-providerRail.clientWidth),here=providerRail.scrollLeft;
    const edge=rtl?'right':'left';
    const wanted=here+item.getBoundingClientRect()[edge]-rail[edge]-forward*parseFloat(getComputedStyle(providerRail).paddingInlineStart||'0');
    const delta=forward*Math.max(0,Math.min(max,wanted*forward))-here;
    providerScrollLock=performance.now()+850;
    providerRail.scrollBy({left:delta,behavior:smooth?noMotion():'instant'});
  }
}
function reflectedStep(index,direction,total){
  if(total<2)return [0,1];
  if(index>=total-1)direction=-1;else if(index<=0)direction=1;
  return [index+direction,direction];
}
function providerTick(){
  const now=performance.now(),dt=Math.min(now-providerClock,200);providerClock=now;
  if(view==='list'||!providerVisible||providerPaused||providerMotion.matches||document.hidden||now<providerManualUntil
      ||(matchMedia('(hover:hover)').matches&&providerRail.matches(':hover'))||providerRail.contains(document.activeElement))return;
  providerElapsed+=dt;
  if(providerElapsed>=PROVIDER_DELAY){
    const [next,direction]=reflectedStep(providerAt,providerDirection,providerRail.children.length);
    providerDirection=direction;showProvider(next,true);
  }else providerRail.children[providerAt]?.style.setProperty('--cf-ring',(providerElapsed/PROVIDER_DELAY*100).toFixed(1)+'%');
}
function providerManual(step){
  providerManualUntil=performance.now()+1200;
  providerDirection=step;showProvider(providerAt+step,true);
}
function renderProviderCarousel(){
  clearInterval(providerTimer);clearTimeout(providerScrollTimer);
  providerRail.replaceChildren(...providerCatalog.map(p=>{
    const a=p.primary,b=el('button','provider-card'),copy=el('span','provider-copy'),n=el('strong','',a.n);
    b.type='button';n.dir='auto';b.style.setProperty('--h',a.hue);b.setAttribute('aria-label',a.n+t('listSeparator')+providerLabel(a));
    copy.append(n,meta(a),summaryBadges(a,p.builds,{grid:a.pk!=='eu.darken.porter'}));
    b.append(appIcon(a),copy);
    b.addEventListener('click',()=>openDetail(a,p.builds));return b;
  }));
  providerRail.scrollLeft=0;providerDirection=1;showProvider(0);providerClock=performance.now();
  if(providerCatalog.length>1)providerTimer=setInterval(providerTick,80);
  updateProviderControl();
}
function updateProviderControl(){
  const pause=by('providerPause');pause.hidden=providerMotion.matches||providerRail.children.length<2;
  pause.setAttribute('aria-pressed',String(providerPaused));
  pause.setAttribute('aria-label',providerPaused?t('startAutoplay'):t('pauseAutoplay'));
  pause.textContent=providerPaused?'▶':'Ⅱ';
}
if(!detailPage){
by('providerPrev').addEventListener('click',()=>providerManual(-1));
by('providerNext').addEventListener('click',()=>providerManual(1));
by('providerPause').addEventListener('click',()=>{providerPaused=!providerPaused;updateProviderControl();});
providerMotion.addEventListener('change',updateProviderControl);
providerRail.addEventListener('keydown',e=>{if(e.target===providerRail&&['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();providerManual(e.key===(rtl?'ArrowLeft':'ArrowRight')?1:-1);}});
providerRail.addEventListener('pointerdown',()=>{providerManualUntil=performance.now()+2500;providerScrollLock=0;});
providerRail.addEventListener('scroll',()=>{
  if(performance.now()<providerScrollLock)return;
  providerManualUntil=performance.now()+1500;clearTimeout(providerScrollTimer);
  providerScrollTimer=setTimeout(()=>{
    const cards=[...providerRail.children],edge=rtl?'right':'left',start=providerRail.getBoundingClientRect()[edge];
    const closest=cards.reduce((best,card,i)=>Math.abs(card.getBoundingClientRect()[edge]-start)<best.distance
      ?{i,distance:Math.abs(card.getBoundingClientRect()[edge]-start)}:best,{i:0,distance:Infinity});
    const end=providerRail.scrollWidth-providerRail.clientWidth;
    showProvider(end>3&&Math.abs(providerRail.scrollLeft)>=end-3?cards.length-1:closest.i);
  },160);
},{passive:true});
if('IntersectionObserver' in window)new IntersectionObserver(es=>{providerVisible=es[0].isIntersecting;},{threshold:.25}).observe(by('providerCarousel'));
}
function markProviderMatches(q,terms){
  const cards=[...providerRail.children];
  const matches=q?providerCatalog.map((p,i)=>terms.every(t=>p.primary.search.includes(t))?i:-1).filter(i=>i>=0):[];
  const found=new Set(matches);
  for(const [i,card] of cards.entries())card.toggleAttribute('data-query-match',found.has(i));
  const b=by('providerSearchNote');b.hidden=!matches.length;
  if(matches.length){
    b.textContent=t('shelfMatchPrefix')+count.format(matches.length)+' · '+providerCatalog[matches[0]].primary.n;
    b.onclick=()=>{providerManualUntil=performance.now()+2300;showProvider(matches[0],true);cards[matches[0]].focus({preventScroll:true});};
  }
  return matches.length;
}
function storefront(){
  renderProviderCarousel();
  spotlight([]);
  spotlightReady=false;
  const mk=(k,l)=>{const b=button(l,()=>openSection(k),'chip');b.dataset.k=k;return b;};
  by('qn').replaceChildren(mk('',t('all')),...sections().map(s=>mk(s.key,
    ({pending:t('categoryPending'),beta:t('categoryBeta'),status:t('waitingShort')}[s.key]||s.title))));
  const lic=by('license'),set=new Map();for(const p of [...catalog,...betaCatalog]){const l=p.primary.license||'—';set.set(l,(set.get(l)||0)+1);}
  lic.replaceChildren(new Option(t('allLicenses'),''),...[...set].sort((a,b)=>b[1]-a[1]).map(([l,n])=>new Option(l+' ('+count.format(n)+')',l)));
}
function countUp(id,to){const e=by(id);if(!e)return;if(matchMedia('(prefers-reduced-motion:reduce)').matches){e.textContent=count.format(to);return;}const t0=performance.now();(function f(t){const k=Math.min(1,(t-t0)/700);e.textContent=count.format(Math.round(to*(1-Math.pow(1-k,3))));if(k<1)requestAnimationFrame(f);})(t0);}
if(!detailPage)addEventListener('keydown',e=>{
  if(e.key==='/'&&!/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)){
    e.preventDefault();by('query').focus();by('query').scrollIntoView({block:'center'});
  }
});
function openSharedApp(){
  if(!detailPage)return;
  const query=new URLSearchParams(location.search),ids=query.getAll('id');
  const id=ids.length===1?ids[0]:'';
  if(androidPackageId(id)){
    const projects=query.get('edition')==='beta'?betaCatalog:[...catalog,...providerCatalog,...pendingCatalog,...statusCatalog,...betaCatalog];
    for(const project of projects){
      const app=project.builds.find(build=>build.pk===id);
      if(app){openDetail(app,project.builds);return;}
    }
  }
  setNativeLink(null);
  by('detailCover').replaceChildren();
  by('detailBody').replaceChildren(el('h1','',t('sharedAppNotFound')));
  by('detailBody').firstElementChild.id='detailTitle';
  detailRoot.hidden=false;
}
function ingest(raw,origin){
  const rows=Array.isArray(raw)?raw:(raw&&Array.isArray(raw.apps)?raw.apps:null);if(!rows)throw Error('Invalid market catalog');
  const next=rows.map(adapt).filter(Boolean);if(rows.length&&!next.length)throw Error('Invalid market app entries');
  generationTime=Date.parse(str(raw.generatedAt));limit=24;
  const providers=new Map();
  if(Array.isArray(raw.providers))for(const a of raw.providers.map(adapt).filter(Boolean)){
    const key=providerKey(a);if(a.providerKind&&a.repo&&!providers.has(key))providers.set(key,a);
  }
  providerCatalog=[...providers.values()].sort((a,b)=>Number(b.providerKind==='official')-Number(a.providerKind==='official')||collator.compare(a.n,b.n)).map(a=>({primary:a,builds:[a]}));
  const normal=next.filter(a=>!a.beta&&!providers.has(providerKey(a)));
  catalog=groupProjects(normal);
  const existing=new Set(normal.map(a=>a.pk));pendingCatalog=[];betaCatalog=[];statusCatalog=[];
  try{const pending=JSON.parse(by('cfPendingData').textContent||'null');
    if(pending&&pending.generatedAt===raw.generatedAt){
      if(Array.isArray(pending.apps))pendingCatalog=pending.apps.map(adapt).filter(a=>a?.pendingReview&&!a.beta&&!existing.has(a.pk)&&!providers.has(providerKey(a))).map(a=>({primary:a,builds:[a]}));
      if(Array.isArray(pending.statusApps))statusCatalog=pending.statusApps
        .map(a=>adapt({package:a?.package,name:a?.name,repository:a?.repository,
          shortDescription:a?.shortDescription,longDescription:a?.longDescription,icon:a?.icon,banner:a?.banner,
          statusOnly:true,awaitingStable:true,publisherMetadataDeclared:true}))
        .filter(a=>a&&!existing.has(a.pk)&&!providers.has(providerKey(a))).map(a=>({primary:a,builds:[a]}));
      if(Array.isArray(pending.betaApps)){
        const unique=new Map();
        for(const a of pending.betaApps.map(adapt))if(a?.beta&&a.apk&&!a.downloadReview&&!providers.has(providerKey(a))){
          const key=JSON.stringify([providerKey(a),a.tag,a.code,a.apk]);if(!unique.has(key))unique.set(key,a);
        }
        betaCatalog=[...unique.values()].map(a=>({primary:a,builds:[a]}));
      }
    }
  }catch{}
  sectionCache=null;
  if(!detailPage&&catFilter&&!sections().some(x=>x.key===catFilter))catFilter='';
  const renderHome=()=>{
    const open=catalog.filter(a=>a.primary.source==='open_source').length,closed=catalog.filter(a=>a.primary.source==='no_source_found').length;
    for(const [id,n] of [['nAll',catalog.length],['nOpen',open],['nClosed',closed],['nOther',catalog.length-open-closed]])countUp(id,n);
    storefront();note(time(generationTime)?t('catalogDatePrefix')+time(generationTime):origin,'live');by('toolbar').hidden=by('results').hidden=false;render();
  };
  if(!detailPage)renderHome();
}
function rerender(){limit=24;render();}
function resetAll(){by('query').value=by('source').value=by('publisher').value=by('license').value='';by('sort').value='recent';setRole('');catFilter='';}
function resetFilters(){resetAll();rerender();}
function toggleFilters(open,focus=true){
  by('adv').hidden=!open;by('advBtn').setAttribute('aria-expanded',String(open));
  if(focus)by(open?'filtersDone':'advBtn').focus({preventScroll:true});
}
if(!detailPage){
by('advBtn').addEventListener('click',()=>toggleFilters(by('adv').hidden));
by('filtersDone').addEventListener('click',()=>toggleFilters(false));
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!by('adv').hidden){e.preventDefault();toggleFilters(false);}});
document.addEventListener('click',e=>{if(!by('adv').hidden&&!by('toolbar').contains(e.target)&&matchMedia('(max-width:700px)').matches)toggleFilters(false,false);});
for(const b of roleButtons)b.addEventListener('click',()=>{
  setRole(b.dataset.role);catFilter=syncCategory(catFilter,roleFilter,by('source').value);rerender();
});
by('resetFilters').addEventListener('click',resetFilters);
by('clearQuery').addEventListener('click',()=>{by('query').value='';rerender();by('query').focus();});
for(const id of ['query','source','publisher','license','sort'])by(id).addEventListener(id==='query'?'input':'change',()=>{
  if(id==='source')catFilter=syncCategory(catFilter,roleFilter,by('source').value);
  rerender();
});
by('more').addEventListener('click',()=>fill());
if('IntersectionObserver' in window){io=new IntersectionObserver(es=>{if(es[0].isIntersecting&&view!=='store'&&!by('cards').hidden&&shown<current.length){fill();io.unobserve(by('sentinel'));io.observe(by('sentinel'));}},{rootMargin:'900px'});io.observe(by('sentinel'));}
by('vStore').addEventListener('click',()=>setView('store'));by('vGrid').addEventListener('click',()=>setView('grid'));by('vList').addEventListener('click',()=>setView('list'));
try{const v=localStorage.getItem('cfView');setView(v==='list'||v==='grid'?v:'store')}catch{setView('store')}

}

async function loadMarket(startup=fetchMarketCatalog().then(data=>({data}),()=>null)){
  showMarketLoading();
  note(t('loadingCatalog'));
  by('empty').hidden=true;
  try{
    const loaded=await startup;
    if(!loaded)throw Error('Catalog unavailable');
    ingest(loaded.data,t('catalogData'));
    openSharedApp();
  }catch{
    note(t('catalogFailed'),'error');
    empty(t('appsFailed'),t('retryNote'),t('retry'),()=>loadMarket());
  }finally{finishMarketLoading();}
}
loadMarket(marketStartup);

})();
