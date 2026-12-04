import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {createRequire} from 'node:module';
import {homedir} from 'node:os';
import http from 'node:http';
const out=path.dirname(fileURLToPath(import.meta.url)),root=path.dirname(out);
const require=createRequire(import.meta.url);
let chromium;try{({chromium}=require('playwright'))}catch{for(const d of await fs.readdir(path.join(homedir(),'.npm/_npx')).catch(()=>[])){try{({chromium}=require(path.join(homedir(),'.npm/_npx',d,'node_modules/playwright')));break}catch{}}}if(!chromium)throw Error('Playwright missing');
const css=await fs.readFile(path.join(out,'source/cover.css'),'utf8');
const hudCss=await fs.readFile(path.join(out,'source/cover-hud.css'),'utf8');
const polar=(r,a)=>[160+r*Math.cos(a*Math.PI/180),160+r*Math.sin(a*Math.PI/180)];
const pt=a=>a.map(n=>n.toFixed(2)).join(' ');
const icons=[`<path d="M-10 9V-8h15v14M-10-8V-14L5-17"/><ellipse cx="-15" cy="11" rx="5" ry="4"/><ellipse cx="0" cy="8" rx="5" ry="4"/>`,`<path d="M-13 9V-2a13 13 0 0 1 26 0V9M-13 1h5v13h-5zM8 1h5v13H8z"/>`,`<rect x="-6" y="-16" width="12" height="24" rx="6"/><path d="M-12-1v4a12 12 0 0 0 24 0V-1M0 15v7m-8 0H8"/>`,`<path d="M2-19-12 3h11l-3 17L13-5H2z"/>`,`<circle r="16"/><circle r="5"/><path d="M-10-5a11 11 0 0 1 11-6m-2 22a11 11 0 0 0 11-6"/>`,`<path d="M-17 0h5l4-12 8 25 7-22 4 9h6"/>`,`<rect x="-16" y="-10" width="32" height="23" rx="3"/><path d="M-16-10 9-19M-10-3h10m-10 7h10"/><circle cx="9" cy="3" r="4"/>`,`<path d="M5-16a17 17 0 1 0 11 22A14 14 0 0 1 5-16z"/>`];
function wheel(){let wedges='';for(let i=0;i<8;i++){let a=-112.5+i*45+1.8,b=a+41.4;const active=i===2;const p1=polar(151,a),p2=polar(151,b),p3=polar(94,b),p4=polar(94,a);const mid=polar(122,(a+b)/2);wedges+=`<path d="M${pt(p1)}A151 151 0 0 1 ${pt(p2)}L${pt(p3)}A94 94 0 0 0 ${pt(p4)}Z" fill="${active?'#ff3b91d9':'#111622c9'}" stroke="${active?'#ffb4d7':'#f0f5ff4d'}" stroke-width="${active?2:1}"/><g transform="translate(${pt(mid)})" fill="none" stroke="${active?'#fff':'#dce3ed'}" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round">${icons[i]}</g>`}return `<svg class="wheel" viewBox="0 0 320 320" aria-label="电台切台轮盘示意" data-key="wheel">${wedges}<circle cx="160" cy="160" r="89" fill="#090d17e6" stroke="#dce6f955"/><g fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round"><path d="M160 143v-24m-8 24 8-24 8 24m-13-9h10m-18-18a20 20 0 0 0 0 21m26-21a20 20 0 0 1 0 21m-31-27a29 29 0 0 0 0 33m36-33a29 29 0 0 1 0 33"/></g><text x="160" y="174" fill="white" font-family="Arial" font-weight="900" font-size="24" text-anchor="middle">GTA6 FM</text><circle cx="121" cy="199" r="4.5" fill="#ff4c6d"/><text x="168" y="205" fill="#ffb1bf" font-family="Arial" font-weight="700" font-size="15" letter-spacing="1" text-anchor="middle">ON AIR</text></svg>`}
const status=(split=false)=>`<div class="status" data-key="status"><div class="status-left"><i class="dot"></i>${split?'实时精校匹配':'实时识别同步中 · Opus精校字幕'}</div>${split?'<small>EN / 中文</small>':'<div class="status-right">双语原声同步</div>'}</div>`;
const logo=`<img class="logo" src="/output_tool/references/gta-vi-official.png" alt="GTA VI" data-key="logo">`;
const hud=`<img class="bg" src="/output_tool/references/official-grotti-cheetah-01.jpg"><div class="title-veil"></div><div class="caption-veil"></div><div class="badge" data-key="badge">自费2万手搓 · 30小时全电台精校</div><div class="title"><div class="title-line first" data-key="title1"><span class="outline" aria-hidden="true">R星不做 我来做！</span><span class="ink">R星不做 我来做！</span></div><div class="title-line second" data-key="title2"><span class="outline" aria-hidden="true">GTA6电台实时字幕</span><span class="ink">GTA6电台实时字幕</span></div></div>${wheel().replaceAll('#111622c9','#11162266').replaceAll('#ff3b91d9','#ff5b9c99').replaceAll('#090d17e6','#090d176e').replaceAll('#dce6f955','#dce6f938').replace(/<circle cx="121"[\s\S]*?<\/text>/,'')}<div class="captions" data-key="subtitle-strip"><div class="live" data-key="live"><i></i>实时翻译中</div><div class="english" data-key="english">“I also do post-mortem spiritual divorces.”</div><div class="chinese" data-key="chinese">本人同样承接「<span>死后离婚</span>」业务！</div></div><div class="arrow-label" data-key="arrow-label">开车实时出中字!</div><svg class="hand-arrow" viewBox="0 0 270 110" fill="none" aria-hidden="true"><g stroke="#171403" stroke-width="13" stroke-linecap="round" stroke-linejoin="round"><path d="M245 8C186 2 167 29 151 58C135 86 93 96 24 95"/><path d="M47 79 24 95 48 107"/></g><g stroke="#ffd60a" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"><path d="M245 8C186 2 167 29 151 58C135 86 93 96 24 95"/><path d="M47 79 24 95 48 107"/></g></svg>`;
const cross=`<svg width="29" height="29" viewBox="0 0 30 30"><path d="m7 7 16 16M23 7 7 23" fill="none" stroke="#ee8197" stroke-width="5" stroke-linecap="round"/></svg>`;
const tick=`<svg width="31" height="29" viewBox="0 0 31 29"><path d="m4 14 8 8L27 5" fill="none" stroke="#062f2c" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
const split=`<img class="bg" src="/output_tool/references/tool-driving-generated-original.png"><img class="bg gray" src="/output_tool/references/tool-driving-generated-original.png"><div class="dim-left"></div><div class="dim-right"></div><svg class="slash" viewBox="0 0 1920 1080"><path d="M1037-12 845 1092" stroke="#fa6aad" stroke-width="13"/><path d="M1037-12 845 1092" stroke="#fff0f8" stroke-width="4"/></svg><div class="split-tag before" data-key="before-label">${cross}以前玩GTA开车</div><div class="split-tag after" data-key="after-label">${tick}用了实时翻译工具后</div><div class="before-title" data-key="before-title">开车全靠盲听</div><div class="bubble b1" data-key="qmark">???</div><div class="bubble b2" data-key="blah">Blah blah...</div><div class="bubble b3" data-key="bubble1">听天书</div><div class="bubble b4" data-key="bubble2">纯纯听个响</div><div class="after-title" data-key="after-title">现在，<span class="hl">连这都听懂了</span></div>${logo}<div class="card" data-key="subtitle-card">${status(true)}<div class="english" data-key="english">“I also do post-mortem spiritual divorces.”</div><div class="chinese" data-key="chinese">本人同样承接<br><span class="hl">“死后冥婚解离”</span>业务！</div></div><div class="real-quote" data-key="quote">离谱，但真是电台原台词</div><div class="banner" data-key="banner"><div class="banner-stripe"></div><div class="banner-stripe end"></div><div class="banner-content"><div class="banner-title" data-key="banner-title">告别开车听天书！</div><div class="banner-sub" data-key="banner-sub"><strong>自费2万手搓</strong> · GTA6电台<span class="hl">实时翻</span></div></div></div><div class="provenance" data-key="provenance">效果示意 · El Otro Lado EP02 原字幕</div><div class="safe-bottom"></div>`;
const allVariants=[['cover_v1_hud','hud',hud],['cover_v2_split','split',split]];
const only=process.argv.find(a=>a.startsWith('--only='))?.slice(7);
const variants=only?allVariants.filter(v=>v[0]===only):allVariants;
if(!variants.length)throw Error('Unknown cover id');
for(const [id,cls,body] of variants)await fs.writeFile(path.join(out,'source',`${id}.html`),`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>${id}</title><style>${cls==='hud'?hudCss:css}</style><body><main class="${cls}">${body}</main></body></html>`);
const mime={'.html':'text/html; charset=utf-8','.css':'text/css','.png':'image/png','.jpg':'image/jpeg','.otf':'font/otf'};
const server=http.createServer(async(req,res)=>{try{let p=path.resolve(root,'.'+decodeURIComponent(new URL(req.url,'http://localhost').pathname));if(!p.startsWith(root+path.sep))throw Error('Bad path');res.setHeader('Content-Type',mime[path.extname(p)]||'application/octet-stream');res.end(await fs.readFile(p))}catch{res.statusCode=404;res.end('Not found')}});await new Promise(r=>server.listen(0,'127.0.0.1',r));
const browser=await chromium.launch({headless:true,channel:'chrome'});
const page=await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});const report=[];
try{
 for(const [id] of variants){
  await page.goto(`http://127.0.0.1:${server.address().port}/output_tool/source/${id}.html`);
  await page.evaluate(async()=>{await document.fonts.ready;await Promise.all([...document.images].map(i=>i.decode()))});
  const rects=await page.evaluate(()=>[...document.querySelectorAll('[data-key]')].map(e=>{const b=e.getBoundingClientRect();return{key:e.dataset.key,x:b.x,y:b.y,width:b.width,height:b.height,right:b.right,bottom:b.bottom,scrollWidth:e.scrollWidth,clientWidth:e.clientWidth,transform:getComputedStyle(e).transform}}));
  const errors=rects.filter(e=>e.x<20||e.right>1900||e.y<20||e.bottom>900||e.scrollWidth>e.clientWidth+2);
  if(errors.length)throw Error(id+' invalid layout: '+JSON.stringify(errors));
  await page.screenshot({path:path.join(out,id+'.png')});
  await page.screenshot({path:path.join(out,id+'.jpg'),type:'jpeg',quality:95});
  report.push({id,width:1920,height:1080,safeBottom:180,elements:rects});
  console.log(id+' rendered; text and strip bounds within safe area');
 }
 let old=[];try{old=JSON.parse(await fs.readFile(path.join(out,'layout-check.json'),'utf8'))}catch{}
 await fs.writeFile(path.join(out,'layout-check.json'),JSON.stringify([...old.filter(r=>!report.some(v=>v.id===r.id)),...report],null,2));
 if(variants.length===1){
  await page.setViewportSize({width:640,height:360});
  await page.setContent(`<html><body style="margin:0"><img src="http://127.0.0.1:${server.address().port}/output_tool/${variants[0][0]}.png" width="640" height="360"></body></html>`);
  await page.evaluate(async()=>{await Promise.all([...document.images].map(i=>i.decode()))});
  await page.screenshot({path:path.join(out,'preview-hud.png')});
 }
}finally{await browser.close();await new Promise(r=>server.close(r));}
