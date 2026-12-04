"""Full contextual text audit of the accepted 760-song SRT package; no timing edits."""
from __future__ import annotations
import argparse,collections,concurrent.futures,csv,hashlib,json,os,re,shutil,sys,time,traceback,zipfile
from datetime import datetime
from pathlib import Path
sys.path.insert(0,'/Users/liusihang/Documents/ChatGPT/GTA6Sub')
from scripts.translation_sub2api import Sub2API,RequestFailed
BASE=Path('/Volumes/sata12T/GTA6Video/outputs/GameSub-歌曲歌词初转-2026-12-03')
SOURCE=BASE/'GameSub-歌曲字幕最终版760份-2026-12-04'
WORK=Path(__file__).parent
DEST=BASE/'GameSub-歌曲字幕文本核查修订760份-2026-12-05'
PROTECTED={'2e2e5a90','d8879bf4','f81b0c02'}
NATIVE='a06b3bcd'
POLICY='song-basic-text-audit-v1'
PROMPT='''你负责检查已经交付的GTA歌曲双语字幕。用户只要求最基本的意思通顺、忠实于给定原文、无乱码和无多余符号。逐首通读输入中的全部cue及上下句，发现真实问题才改；保留已通顺的译词，不追求文学改写，不统一文风。输入是多首完整歌曲；同首重复原句应保持译意一致，但允许上下文必要差别。
检查：1乱码、颜文字、转义残留、多余加号井号、无关符号；2明显直译腔、语法不通、错别字、无根据的增加；3中文与给定原文明显错义或人称/否定关系错；4译注、网页释义、作者感想混入歌词；5中英文位置颠倒或语言字段误放；6明显未译的实义原文、被音译冒充译词。
不重新识别音频，不补全无法从给定文字确认的原词；不要凭上下文猜歌词，不把原文可疑处翻成确定事实。保留粗口、性暗示、暴力原有力度，不自行净化也不加码。星号遮字按原样保留，禁止推测还原。原文非英语时依据实际语言判断，不强行改为英语。短句、歌词碎片、呼唱和真正的无词音节可以保留；不要把有实义却不懂的外语随意音译。括号里的真实和声/呼唱属于歌词，括号里的写作备注和释义需要去掉或改成简短声音说明。已有[消音]、[器乐]等有实际用途的说明可以保留。只在缺少可靠原词/翻译依据时提issue，不臆造译义。
text是原文，translation是中文。通常只改translation。text只允许清除明确的符号/转义残留或修复中外文放反；禁止依记忆修改实唱用词。确需对换字段时同时给出text和translation，保持原有内容。原生中文/粤语记录只检查字符，不改写原词。保护标记display_override的3首只检查字符，保持“纯音乐，请欣赏”。不合并、不拆分、不移动cue内容，不改时间。
返回一个JSON对象：
{"checked":[{"id":"歌曲id","cues":条数}],"edits":[{"id":"cue完整id","translation":"修改后中文","reason":"具体原因，40字以内"}],"issues":[{"id":"cue完整id","kind":"source_uncertain|translation_unresolved|phonetic_only","reason":"具体不确定点，60字以内"}]}
edits只列实改条目；需要改原文时添加text字段。无需改translation而只修原文时可只给text。issues只列无法在文本范围内解决且影响理解的问题，已能修好的不要列issue。checked必须列齐所有输入歌曲并填准确条数。不要返回markdown或完整重写后的歌曲。'''
REVIEW='''你独立复审歌曲字幕的基础文本修订。输入包含每首完整原稿及拟修改的cue。逐项判断候选是否消除了乱码、多余符号、明显不通顺、明显错义或无关释义，同时忠实于给定原文及上下文。不要为了避免一切修改而保留明显错误；清晰的错译可纠正。自然口语和粗口本身可以保留。只在候选确实更正确或更通顺时accept；候选擅自补词、改变原意、人称、否定、数字或粗口力度时keep；若候选方向正确但仍有明显问题，可以revise，提供一个更稳妥的替代。
不查音频，不凭记忆重写实唱原文，不还原星号遮字。原文的实词改动只允许修复中外文放反；可清除转义、乱码、颜文字、井号、加号等明确残留。确实不能解决的语义问题保留原稿并说明。
只返回JSON：{"decisions":[{"id":"cue完整id","decision":"accept|keep|revise","reason":"具体原因，40字以内","translation":"仅revise时需给最终中文","text":"仅revise且确需改原文时给"}]}。必须逐项返回所有候选，不能遗漏或增加id。'''

def dump(path,value):
 path.parent.mkdir(parents=True,exist_ok=True)
 temp=path.with_suffix(path.suffix+'.tmp')
 temp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n');temp.replace(path)
def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
def parse(path):
 result=[]
 for n,b in enumerate(re.split(r'\n\s*\n',path.read_text(encoding='utf-8-sig').strip()),1):
  lines=b.splitlines();assert lines[0]==str(n) and len(lines)>=3,(path,n)
  result.append((lines[1],lines[2:]))
 return result

def scan(tracks):
 flags=[]
 rules={
 'invisible':r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufeff\u200b-\u200f\u202a-\u202e\u2060-\u206f]',
 'replacement':r'\ufffd','escape':r'\\[\x27"nrt/]','plus_hash':r'[+＋#＃]',
 'emoticon':r'⸝|ᴗ|⭐','underscore':r'_',
 'web_markup':r'```|&(?:amp|quot|lt|gt|nbsp);|</?\w+[^>]*>',
 'diagnostic':r'\[(?:待核|待复核|时间待核|原词不明|听不清)\]|【(?:待核|待复核)】',
 }
 for t in tracks:
  for c in t['cues']:
   for field in ['text','translation']:
    val=c.get(field,'')
    for kind,pat in rules.items():
     if re.search(pat,val):flags.append(dict(track_id=t['id'],title=t['title'],id=c['id'],field=field,kind=kind,value=val))
 return flags

def prepare():
 raw=json.loads((SOURCE/'internal/cleaned-cues.json').read_text())['tracks'];tracks=[];mechanical=[]
 for t in raw:
  cues=[dict(c) for c in t['cues'] if c['text'].strip()]
  srt=parse(SOURCE/'srt'/f"{t['id']}.srt")
  assert len(cues)==len(srt)
  for c,(stamp,body) in zip(cues,srt):
   expected=([c['translation']] if c['translation'] else [])+[c['text']]
   assert '\n'.join(expected)=='\n'.join(body),(t['id'],c['id'])
   c['stamp']=stamp
  tr={k:t[k] for k in ['id','title','artist','duration_ms']};tr['display_override']=t['id'] in PROTECTED;tr['native_chinese']=t['id']==NATIVE;tr['cues']=cues
  tracks.append(tr)
 assert len(tracks)==760 and sum(len(t['cues']) for t in tracks)==32260
 dump(WORK/'baseline.json',tracks)
 dump(WORK/'initial-character-findings.json',scan(tracks))
 clean=json.loads(json.dumps(tracks))
 for t in clean:
  for c in t['cues']:
   for field in ['text','translation']:
    old=c[field];new=old.replace('\ufeff','').replace("\\'", "'").replace('\\"','"')
    new=new.replace('⸝⸝･ᴗ･⸝⸝','').replace('⭐','')
    if t['id']=='37153765':new=re.sub(r'\s*#\s*',' ',new).strip()
    if '+' in new:
     new=new.replace('+','与' if t['id']=='347109f4' else ('，' if field=='translation' else ', '))
    new=new.strip()
    if new!=old:
     c[field]=new;mechanical.append(dict(id=c['id'],track_id=t['id'],title=t['title'],field=field,before=old,after=new,reason='清除明确的隐藏字符、转义、颜文字或分隔符残留'))
 dump(WORK/'mechanical-edits.json',mechanical);dump(WORK/'input.json',clean)
 batches=[];batch=[];size=0;count=0
 for t in clean:
  n=sum(len(c['text'])+len(c['translation']) for c in t['cues'])
  if batch and (size+n>10500 or count+len(t['cues'])>230 or len(batch)>=5):batches.append(batch);batch=[];size=0;count=0
  batch.append(t);size+=n;count+=len(t['cues'])
 if batch:batches.append(batch)
 dump(WORK/'batches.json',[[t['id'] for t in batch] for batch in batches])
 dump(WORK/'progress.json',dict(stage='prepared',tracks=760,cues=32260,batches=len(batches),mechanical_edits=len(mechanical)))
 print(json.dumps({'prepared_tracks':len(tracks),'batches':len(batches),'mechanical_edits':len(mechanical)},ensure_ascii=False),flush=True)

def compact(t):
 return dict(id=t['id'],title=t['title'],artist=t['artist'],display_override=t['display_override'],native_chinese=t['native_chinese'],cues=[{'id':c['id'],'text':c['text'],'translation':c['translation']} for c in t['cues']])
def obj(value):
 m=re.fullmatch(r'\s*```(?:json)?\s*(.*?)\s*```\s*',value,re.S|re.I)
 return json.loads(m[1] if m else value)

def valid_audit(data,tracks):
 assert isinstance(data,dict) and isinstance(data.get('checked'),list)
 assert {r['id']:r['cues'] for r in data['checked']}=={t['id']:len(t['cues']) for t in tracks}
 assert len(data['checked'])==len(tracks)
 cues={c['id']:c for t in tracks for c in t['cues']};protected={c['id'] for t in tracks if t['display_override'] or t['native_chinese'] for c in t['cues']}
 edits=data.get('edits');issues=data.get('issues');assert isinstance(edits,list) and isinstance(issues,list)
 assert len({e['id'] for e in edits})==len(edits)
 for e in edits:
  assert e['id'] in cues and e.get('reason') and any(f in e for f in ['text','translation'])
  assert e['id'] not in protected,'protected record must remain intact after mechanical cleanup'
  assert all(isinstance(e[f],str) and e[f].strip() and '\n' not in e[f] and '\r' not in e[f] for f in ['text','translation'] if f in e)
 for e in issues:assert e['id'] in cues and e.get('kind') in ['source_uncertain','translation_unresolved','phonetic_only'] and e.get('reason')
 return data

def request(api,prompt,stage,path,validate):
 for attempt in range(4):
  try:
   value=api.ask(prompt+('\n上次响应格式无效或调用失败，请严格返回完整JSON。' if attempt else ''),stage,max_output_tokens=16000)
   data=validate(obj(value));dump(path,data);return data
  except Exception as exc:
   if attempt==3:raise
   print(json.dumps({'retry':stage,'attempt':attempt+1,'error':str(exc)[:120]},ensure_ascii=False),flush=True)
   time.sleep(min(3*(attempt+1),9))

def load_batches():
 tracks=json.loads((WORK/'input.json').read_text());by={t['id']:t for t in tracks}
 return [[by[k] for k in ids] for ids in json.loads((WORK/'batches.json').read_text())]

def run(args):
 batches=load_batches();api=Sub2API('gpt',WORK/'usage.jsonl',use_local_config=True);api.effort='medium'
 selected=list(enumerate(batches))[args.start:][:args.limit or len(batches)]
 completed=0;failed=[];started=time.monotonic()
 def work(pair):
  i,batch=pair;path=WORK/'audit'/f'{i:04d}.json'
  if path.exists():data=valid_audit(json.loads(path.read_text()),batch)
  else:data=request(api,PROMPT+'\n'+json.dumps([compact(t) for t in batch],ensure_ascii=False,separators=(',',':')),f'audit_{i:04d}',path,lambda d:valid_audit(d,batch))
  edits=data['edits']
  if edits:
   rp=WORK/'review'/f'{i:04d}.json';wanted={e['id'] for e in edits}
   def valid(d):
    assert isinstance(d,dict) and isinstance(d.get('decisions'),list)
    assert len(d['decisions'])==len(wanted) and {r['id'] for r in d['decisions']}==wanted
    for r in d['decisions']:
     assert r['decision'] in ['accept','keep','revise'] and r.get('reason')
     if r['decision']=='revise':assert any(f in r for f in ['text','translation']) and all(isinstance(r[f],str) and r[f].strip() and '\n' not in r[f] for f in ['text','translation'] if f in r)
    return d
   if rp.exists():review=valid(json.loads(rp.read_text()))
   else:review=request(api,REVIEW+'\n'+json.dumps(dict(tracks=[compact(t) for t in batch],proposals=edits),ensure_ascii=False,separators=(',',':')),f'review_{i:04d}',rp,valid)
  else:review={'decisions':[]};dump(WORK/'review'/f'{i:04d}.json',review)
  return i,len(batch),len(edits),len(data['issues']),collections.Counter(r['decision'] for r in review['decisions'])
 with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
  futures={pool.submit(work,pair):pair[0] for pair in selected}
  for future in concurrent.futures.as_completed(futures):
   try:
    i,n,e,iss,dec=future.result();completed+=1
    print(json.dumps(dict(batch=i,complete=completed,total=len(selected),tracks=n,proposals=e,issues=iss,decisions=dict(dec),elapsed=round(time.monotonic()-started)),ensure_ascii=False),flush=True)
   except Exception as exc:
    i=futures[future];failed.append({'batch':i,'error':str(exc)[:250]});print(json.dumps({'failed':failed[-1]},ensure_ascii=False),flush=True)
   dump(WORK/'progress.json',dict(stage='contextual_audit',complete=completed,total=len(selected),failed=failed,elapsed_seconds=round(time.monotonic()-started)))
 if failed:raise RuntimeError(f'{len(failed)} batches failed')

if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('command',choices=['prepare','run']);ap.add_argument('--workers',type=int,default=10);ap.add_argument('--limit',type=int);ap.add_argument('--start',type=int,default=0);args=ap.parse_args()
 if args.command=='prepare':prepare()
 else:run(args)
