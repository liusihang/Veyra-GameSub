import fs from 'node:fs/promises';
import path from 'node:path';
import http from 'node:http';
import {fileURLToPath} from 'node:url';
import {createRequire} from 'node:module';
import {homedir} from 'node:os';
const out=path.dirname(fileURLToPath(import.meta.url));
const root=path.dirname(out);
const require=createRequire(import.meta.url);
let chromium;
try{({chromium}=require('playwright'))}catch{
 for(const folder of await fs.readdir(path.join(homedir(),'.npm/_npx')).catch(()=>[])){
  try{({chromium}=require(path.join(homedir(),'.npm/_npx',folder,'node_modules/playwright')));break}catch{}
 }
}
if(!chromium)throw Error('Existing Playwright runtime unavailable');
const css=await fs.readFile(path.join(out,'source/clean.css'),'utf8');
const common=`<img class="scene" src="/assets/tool_driving_bg.png" alt=""><div class="top-light"></div><div class="bottom-light"></div><header class="heading"><h1><span class="headline" data-key="headline1"><span class="warm">0延迟</span><span class="title-separator" aria-hidden="true"></span><span>全精校</span></span><span class="headline accent" data-key="headline2">GTA6 电台内嵌字幕</span></h1></header>`;
const en=`<p class="english" data-key="english">“I also do post-mortem spiritual divorces.”</p>`;
const zh=`<p class="chinese" data-key="chinese">本人同样承接「<span>死后离婚</span>」业务！</p>`;
const subtitleBody=`<section class="subtitles"><div class="live" data-key="live"><i class="dot"></i>Veyra&nbsp;&nbsp;·&nbsp;&nbsp;音频秒级匹配 · 0延迟同步</div>${en}${zh}</section>`;
const variants=[
 {id:'clean_v1_cinema',cls:'cinema',width:1920,height:1080,body:subtitleBody},
 {id:'clean_v1_cinema_4x3',cls:'cinema ratio-4x3',width:1600,height:1200,body:subtitleBody}
];
for(const v of variants){
 const html=`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>${v.id}</title><style>${css}\nhtml,body,main{width:${v.width}px;height:${v.height}px}</style><body><main class="${v.cls}">${common}${v.body}</main></body></html>`;
 await fs.writeFile(path.join(out,'source',v.id+'.html'),html);
}
const mime={'.png':'image/png','.jpg':'image/jpeg','.html':'text/html; charset=utf-8','.otf':'font/otf'};
const server=http.createServer(async(req,res)=>{
 try{const p=path.resolve(root,'.'+decodeURIComponent(new URL(req.url,'http://localhost').pathname));if(!p.startsWith(root+path.sep))throw Error('bad path');res.setHeader('Content-Type',mime[path.extname(p)]||'application/octet-stream');res.end(await fs.readFile(p))}catch{res.statusCode=404;res.end('Not found')}
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const origin=`http://127.0.0.1:${server.address().port}`;
const browser=await chromium.launch({headless:true,channel:'chrome'});
const page=await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});
const report=[];
try{
 for(const v of variants){
  await page.setViewportSize({width:v.width,height:v.height});
  await page.goto(`${origin}/output_tool/source/${v.id}.html`);
  await page.evaluate(async()=>{await document.fonts.ready;await Promise.all([...document.images].map(i=>i.decode()))});
  const checks=await page.evaluate(()=>{
   const elements=[...document.querySelectorAll('[data-key]')].map(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return{key:e.dataset.key,x:r.x,y:r.y,right:r.right,bottom:r.bottom,width:r.width,height:r.height,stroke:s.webkitTextStrokeWidth,transform:s.transform,scrollWidth:e.scrollWidth,clientWidth:e.clientWidth}});
   return{elements,svgCount:document.querySelectorAll('svg').length,strokes:[...document.querySelectorAll('*')].filter(e=>parseFloat(getComputedStyle(e).webkitTextStrokeWidth)>0).length};
  });
  if(checks.svgCount||checks.strokes)throw Error('Unexpected SVG or text outline');
  const bad=checks.elements.filter(e=>e.x<24||e.right>v.width-24||e.y<24||e.bottom>v.height-140||e.scrollWidth>e.clientWidth+2);
  if(bad.length)throw Error('Layout: '+JSON.stringify(bad));
  if(checks.elements.filter(e=>e.key.startsWith('headline')).some(e=>e.transform!=='none'))throw Error('Transformed headline');
  await page.screenshot({path:path.join(out,v.id+'.png')});
  await page.screenshot({path:path.join(out,v.id+'.jpg'),type:'jpeg',quality:95});
  report.push({id:v.id,width:v.width,height:v.height,...checks});
  console.log(v.id+': '+v.width+'x'+v.height+'; no outlines or SVG; text bounds checked');
 }
 await fs.writeFile(path.join(out,'clean-layout-check.json'),JSON.stringify(report,null,2));
 for(const ext of ['png','jpg'])await fs.copyFile(path.join(out,'clean_v1_cinema.'+ext),path.join(out,'clean_v1_cinema_16x9.'+ext));
 await page.setViewportSize({width:1212,height:528});
 await page.setContent(`<html><body style="background:#15121a;margin:0;display:flex;gap:24px;padding:24px">${variants.map(v=>`<img src="${origin}/output_tool/${v.id}.png" width="${v.width===1920?640:500}" height="${v.width===1920?360:375}">`).join('')}</body></html>`);
 await page.evaluate(async()=>{await Promise.all([...document.images].map(i=>i.decode()))});
 await page.screenshot({path:path.join(out,'clean-v1-two-ratios-preview.png')});
}finally{await browser.close();await new Promise(resolve=>server.close(resolve))}
