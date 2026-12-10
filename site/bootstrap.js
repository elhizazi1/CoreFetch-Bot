'use strict';
const marketThemes=['system','light','dark'];
function preferredMarketTheme(){
  try{const saved=localStorage.getItem('cfTheme');if(marketThemes.includes(saved))return saved;}catch{}
  return 'system';
}
function applyMarketTheme(theme){
  if(!marketThemes.includes(theme))return;
  document.documentElement.dataset.theme=theme;
  const dark=theme==='dark'||(theme==='system'&&window.matchMedia('(prefers-color-scheme: dark)').matches);
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content',dark?'#101015':'#f8f9fd');
}
if(typeof document!=='undefined')applyMarketTheme(preferredMarketTheme());

// Start the same-origin request while the browser is still parsing the page.
async function fetchMarketCatalog(){
  const abort=new AbortController(),timeout=setTimeout(()=>abort.abort(),20000);
  try{
    const response=await fetch('/catalog.json',{credentials:'same-origin',cache:'no-cache',signal:abort.signal});
    if(!response.ok)throw Error('catalog response');
    return await response.json();
  }finally{clearTimeout(timeout);}
}
const marketOnHttp=['https:','http:'].includes(location.protocol);
let marketLoadingWatch;
function finishMarketLoading(){
  clearTimeout(marketLoadingWatch);
  delete document.documentElement.dataset.marketLoading;
  document.getElementById('catalog')?.removeAttribute('aria-busy');
  const startupError=document.getElementById('marketStartupError');
  if(startupError)startupError.hidden=true;
}
function showMarketLoading(){
  finishMarketLoading();
  document.documentElement.dataset.marketLoading='';
  document.getElementById('catalog')?.setAttribute('aria-busy','true');
  // Guard against a missing or interrupted storefront script, not just network errors.
  marketLoadingWatch=setTimeout(()=>{
    finishMarketLoading();
    const startupError=document.getElementById('marketStartupError');
    if(startupError)startupError.hidden=false;
  },25000);
}
if(marketOnHttp&&typeof document!=='undefined')showMarketLoading();
const marketStartup=marketOnHttp?fetchMarketCatalog().then(data=>({data}),()=>null):null;

// English is the default; the URL can override the saved preference.
function preferredMarketLanguage(){
  const valid=value=>['en','ar','zh'].includes(value);
  const requested=new URLSearchParams(location.search||'').get('lang');
  if(valid(requested)){
    try{localStorage.setItem('cfLanguage',requested);}catch{}
    return requested;
  }
  try{const saved=localStorage.getItem('cfLanguage');if(valid(saved))return saved;}catch{}
  return 'en';
}
async function loadMarketLanguage(language){
  const read=async lang=>{
    const response=await fetch('/'+lang+'.json',{credentials:'same-origin',signal:AbortSignal.timeout(8000)});
    if(!response.ok)throw Error('Market language unavailable');
    const messages=await response.json();
    if(typeof messages?.pageTitle!=='string')throw Error('Invalid market language');
    return {language:lang,messages};
  };
  try{return await read(language);}
  catch{if(language!=='en')try{return await read('en');}catch{}return null;}
}
const marketLanguage=preferredMarketLanguage();
const languageStartup=marketOnHttp?loadMarketLanguage(marketLanguage):null;
