"""Remove raw English censor masks introduced into Chinese, using verified references where available."""
import concurrent.futures,json,re,sys,collections,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from audit import WORK,SOURCE,DEST,dump,request
from scripts.translation_sub2api import Sub2API
P='''修复歌曲中文字幕中的遮字串回归。用户要求意思通顺、无奇怪符号。target中的现稿出现了****、b***h、****ing等英文遮字串，这不适合混进中文。
每首提供完整现稿、此前中文和已有发行歌词参考。逐条修复target。只返回中文translation，不修改原文、不改时间或cue数量。优先利用同首已有发行原词中可直接对应的完整词，或原文仍能明确辨认的词义，把该句译成自然中文；原文的部分遮字并不要求中文照抄英文遮字。原稿中已清晰的内容、粗口及性暗示力度要保留，不净化、不加码。此前中文可参考，但不能把无依据内容照搬回来。
重要：此前中文是用户已接受的既有译稿。若原文被遮字，且没有明确证据证明此前中文错了，应保留此前中文在该处已经表达的内容；不能仅因缺少词形证据，就把已有可读中文删成星号或新增缺词标记。只修改可以明确确认的语病、与未遮字部分的矛盾和多余说明。不得凭记忆写新的实词；保留此前中文提供的信息不属于补写原词。若此前中文该处也完全缺失且参考确实无解，才使用“［原词隐去］”。不要出现任何星号、夹英文残词或无关解释。歌曲里本来有意义的英文专名可以保留。不为去星号删掉整句或仅显示笼统声音说明。不新增原文没有的行为、人物、因果或事实。
返回JSON：{"edits":[{"id":"所有target cue id均须返回","translation":"完整最终中文","reason":"具体依据，45字以内"}]}。'''
R='''独立复审对歌曲中文字幕遮字串的修复。每项给出原文、旧中文、含遮字的候选前稿、修复后中文和已保存的发行原词参考。判断修复是否自然、忠实、没有臆补被遮住而无参考支持的词，没有增加原文未有的事实，也没有净化或加重语气。部分遮字若字形已明确辨认或参考中可直接对上，可以在中文表达其词义，原文保持原样。此前中文是已接受的既有译稿。遮字导致证据不足时，保留此前中文已经表达的信息，只修改有明确文本依据的错误；禁止因不确定而删除可读的原稿内容、新增缺词说明。参考和原文没有明确反证时，不能把原稿的既有译义当作新猜词。此前中文该处本来就缺词且没有可靠参考时，才用“［原词隐去］”。不得把星号或b***h等英文遮字串留在中文里。
逐项返回JSON：{"edits":[{"id":"全部候选cue id","translation":"你认可的完整最终中文，可以修正候选","reason":"具体复审理由，45字以内"}]}。'''
def main():
 current=json.loads((DEST/'internal/cleaned-cues.json').read_text())['tracks'];baseline={c['id']:c for t in json.loads((WORK/'baseline.json').read_text()) for c in t['cues']}
 groups=[];targets=[]
 for t in current:
  rows=[c for c in t['cues'] if '*' in c['translation']]
  if not rows:continue
  ref=t.get('lyric_reference','')
  try:ref=json.loads(ref)
  except Exception:pass
  compact=dict(id=t['id'],title=t['title'],artist=t['artist'],reference=ref,cues=[dict(id=c['id'],text=c['text'],translation=c['translation']) for c in t['cues']],target=[dict(id=c['id'],previous_translation=baseline[c['id']]['translation']) for c in rows])
  groups.append(compact);targets.extend(c['id'] for c in rows)
 batches=[groups[i:i+3] for i in range(0,len(groups),3)];api=Sub2API('gpt',WORK/'usage.jsonl',use_local_config=True);api.effort='medium'
 print(json.dumps({'mask_tracks':len(groups),'mask_cues':len(targets),'batches':len(batches)}),flush=True)
 def work(pair):
  i,b=pair;wanted={r['id'] for t in b for r in t['target']}
  def valid(d):
   assert isinstance(d,dict) and isinstance(d.get('edits'),list) and len(d['edits'])==len(wanted) and {r['id'] for r in d['edits']}==wanted
   for r in d['edits']:assert isinstance(r.get('translation'),str) and r['translation'].strip() and '*' not in r['translation'] and '\n' not in r['translation'] and r.get('reason')
   return d
  f=WORK/'mask-preserve-audit'/f'{i:04d}.json';rf=WORK/'mask-preserve-review'/f'{i:04d}.json'
  data=valid(json.loads(f.read_text())) if f.exists() else request(api,P+'\n'+json.dumps(b,ensure_ascii=False,separators=(',',':')),f'mask_preserve_audit_{i:04d}',f,valid)
  review=valid(json.loads(rf.read_text())) if rf.exists() else request(api,R+'\n'+json.dumps(dict(tracks=b,proposals=data['edits']),ensure_ascii=False,separators=(',',':')),f'mask_preserve_review_{i:04d}',rf,valid)
  return i,data,review
 results=[]
 with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
  for i,data,review in pool.map(work,enumerate(batches)):
   results.extend(dict(**r,initial_proposal=next(e['translation'] for e in data['edits'] if e['id']==r['id'])) for r in review['edits'])
   print(json.dumps({'mask_batch':i,'complete_cues':len(results),'total_cues':len(targets)}),flush=True)
 assert len(results)==len(targets) and {r['id'] for r in results}==set(targets)
 dump(WORK/'mask-overrides.json',results)
 print(json.dumps({'mask_repairs_complete':len(results),'unrecoverable_mask_labels':sum('原词隐去' in r['translation'] for r in results)},ensure_ascii=False),flush=True)
if __name__=='__main__':main()
