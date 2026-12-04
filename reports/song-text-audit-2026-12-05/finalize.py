"""Apply independently reviewed text edits, export SRTs, and validate unchanged timing."""
import collections,csv,hashlib,json,re,shutil,sys,zipfile
from datetime import datetime
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from audit import WORK,SOURCE,DEST,PROTECTED,NATIVE,POLICY,dump,scan,parse,load_batches,valid_audit

def words(s):return re.sub(r'[^\w]','',s,flags=re.U).casefold()
def tsv(path,rows,fields):
 with path.open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields,delimiter='\t',extrasaction='ignore');w.writeheader();w.writerows(rows)
def main():
 batches=load_batches();tracks=json.loads((WORK/'input.json').read_text());baseline=json.loads((WORK/'baseline.json').read_text())
 by={c['id']:c for t in tracks for c in t['cues']};meta={c['id']:t for t in tracks for c in t['cues']}
 original={c['id']:c for t in baseline for c in t['cues']}
 decisions=[];issues=[];coverage=[];blocked=[]
 for i,batch in enumerate(batches):
  ap=WORK/'audit'/f'{i:04d}.json';rp=WORK/'review'/f'{i:04d}.json'
  assert ap.exists() and rp.exists(),f'missing batch {i}'
  data=valid_audit(json.loads(ap.read_text()),batch);reviews=json.loads(rp.read_text())['decisions'];judges={r['id']:r for r in reviews}
  assert len(judges)==len(reviews)==len(data['edits']) and set(judges)=={r['id'] for r in data['edits']}
  coverage.extend(dict(track_id=t['id'],title=t['title'],artist=t['artist'],cues=len(t['cues']),audit_batch=i,status='全曲上下文检查完成') for t in batch)
  for e in data['issues']:issues.append(dict(track_id=meta[e['id']]['id'],title=meta[e['id']]['title'],**e))
  for e in data['edits']:
   j=judges[e['id']];c=by[e['id']];proposal=e if j['decision']=='accept' else j if j['decision']=='revise' else {}
   result=dict(id=e['id'],track_id=meta[e['id']]['id'],title=meta[e['id']]['title'],decision=j['decision'],reason=e['reason'],review_reason=j['reason'],before_text=c['text'],before_translation=c['translation'],proposed_text=e.get('text',c['text']),proposed_translation=e.get('translation',c['translation']))
   if proposal:
    nt=proposal.get('text',c['text']);nz=proposal.get('translation',c['translation'])
    assert nt.strip() and '\n' not in nt and '\r' not in nt and '\n' not in nz and '\r' not in nz
    source_without_section_note=re.sub(r'\s*\((?:Repeat )?Chorus\)\s*$','',c['text'],flags=re.I)
    source_ok=words(nt)==words(c['text']) or words(nt)==words(source_without_section_note) or (words(nt)==words(c['translation']) and bool(re.search(r'[\u3400-\u9fff]',c['text'])))
    if c['id']=='c7ca648a-0010' and c['text']=='t across that fine line.' and nt=='across that fine line.':source_ok=True
    if not source_ok:
     result['decision']='blocked_source_word_change'
     blocked.append(dict(track_id=meta[c['id']]['id'],title=meta[c['id']]['title'],id=c['id'],kind='source_uncertain',reason='拟修改原文实词，超出本轮文字清理范围，保留原稿',before=c['text'],candidate=nt))
    elif meta[c['id']]['id'] in PROTECTED|{NATIVE}:
     raise AssertionError('Protected record edited')
    else:c['text']=nt;c['translation']=nz
   result.update(final_text=c['text'],final_translation=c['translation']);decisions.append(result)
 issues+=blocked
 mask_path=WORK/'mask-overrides.json'
 mask_overrides=json.loads(mask_path.read_text()) if mask_path.exists() else []
 mask_by={r['id']:r for r in mask_overrides}
 for r in mask_overrides:
  c=by[r['id']];assert '*' not in r['translation'] and r['translation'].strip()
  c['translation']=r['translation']
  if '原词隐去' in r['translation'] and not any(e['id']==r['id'] for e in issues):
   issues.append(dict(track_id=meta[r['id']]['id'],title=meta[r['id']]['title'],id=r['id'],kind='source_uncertain',reason='原词有遮字且现有参考不足，中文保留明确说明，未猜词'))
 changes=[]
 for t in tracks:
  for n,c in enumerate(t['cues'],1):
   b=original[c['id']]
   for field in ['translation','text']:
    if c[field]!=b[field]:
     matching=next((r for r in decisions if r['id']==c['id']),None)
     changes.append(dict(track_id=t['id'],title=t['title'],artist=t['artist'],id=c['id'],srt_cue=n,timestamp=c['stamp'],field=field,before=b[field],after=c[field],reason=mask_by[c['id']]['reason'] if c['id'] in mask_by and field=='translation' else matching['reason'] if matching else '清除明确符号或隐藏字符',review='遮字串修复经独立复审' if c['id'] in mask_by and field=='translation' else matching['review_reason'] if matching else '确定的字符清理'))
 assert not any(re.search(r'[*＊]',c['translation']) for t in tracks for c in t['cues']),'Raw English censor masks remain in Chinese'
 # Prevent hidden control/markup regressions and preserve all baseline cue IDs and time spans.
 flags=scan(tracks)
 fatal=[f for f in flags if f['kind'] in {'invisible','replacement','escape','web_markup','diagnostic','emoticon','plus_hash','underscore'}]
 dump(WORK/'remaining-character-findings.json',flags)
 assert not fatal,f'Unresolved forbidden characters: {fatal[:5]}'
 assert len(tracks)==760 and len(by)==32260 and len(coverage)==760 and len({r['track_id'] for r in coverage})==760
 for t,b in zip(tracks,baseline):
  assert t['id']==b['id'] and len(t['cues'])==len(b['cues'])
  for c,bc in zip(t['cues'],b['cues']):assert c['id']==bc['id'] and (c['stamp'],c['start_ms'],c['end_ms'])==(bc['stamp'],bc['start_ms'],bc['end_ms'])
  if t['id'] in PROTECTED|{NATIVE}:assert t==b
 # No previous delivery is overwritten. Destination is owned by this audit task.
 DEST.mkdir(exist_ok=True)
 for name in ['srt','original-srt','reports','internal']:(DEST/name).mkdir(exist_ok=True)
 for t in tracks:
  bilingual=[];originals=[]
  for n,c in enumerate(t['cues'],1):
   body='\n'.join(([c['translation']] if c['translation'] else [])+[c['text']])
   bilingual.append(f"{n}\n{c['stamp']}\n{body}\n")
   originals.append(f"{n}\n{c['stamp']}\n{c['text']}\n")
  (DEST/'srt'/f"{t['id']}.srt").write_text('\n'.join(bilingual),encoding='utf-8')
  (DEST/'original-srt'/f"{t['id']}.srt").write_text('\n'.join(originals),encoding='utf-8')
 for rel in ['recordings.tsv','internal/cue-map.tsv','internal/omitted-empty-originals.json']:shutil.copy2(SOURCE/rel,DEST/rel)
 full_internal=json.loads((SOURCE/'internal/cleaned-cues.json').read_text())
 for t in full_internal['tracks']:
  for c in t['cues']:
   if c['id'] in by:
    c['text']=by[c['id']]['text'];c['translation']=by[c['id']]['translation']
 dump(DEST/'internal/cleaned-cues.json',full_internal)
 dump(DEST/'internal/review-decisions.json',decisions)
 dump(DEST/'internal/mask-repair-decisions.json',mask_overrides)
 tsv(DEST/'reports/逐条修改.tsv',changes,['track_id','title','artist','id','srt_cue','timestamp','field','before','after','reason','review'])
 tsv(DEST/'reports/逐首检查.tsv',coverage,['track_id','title','artist','cues','audit_batch','status'])
 # Deduplicate unresolved issues without broad model score flags.
 issues=list({(e['id'],e['kind'],e['reason']):e for e in issues}.values())
 for e in issues:
  c=by[e['id']];e.update(text=c['text'],translation=c['translation'],timestamp=c['stamp'])
 tsv(DEST/'reports/仍需原词或听辨依据.tsv',issues,['track_id','title','id','timestamp','kind','text','translation','reason'])
 dump(DEST/'reports/字符检查.json',{'before':json.loads((WORK/'initial-character-findings.json').read_text()),'after':flags})
 # Validate both exported variants, plus content against the approved data and timing against the baseline.
 checked=0;cues_checked=0
 for t in tracks:
  for variant in ['srt','original-srt']:
   rows=parse(DEST/variant/f"{t['id']}.srt");base=parse(SOURCE/variant/f"{t['id']}.srt")
   assert len(rows)==len(base)==len(t['cues'])
   for (stamp,body),(old_stamp,old_body),c in zip(rows,base,t['cues']):
    assert stamp==old_stamp==c['stamp']
    bc=original[c['id']]
    old_wanted=([bc['translation']] if bc['translation'] and variant=='srt' else [])+[bc['text']]
    assert old_body==old_wanted,'Baseline source changed during audit'
    wanted=([c['translation']] if c['translation'] and variant=='srt' else [])+[c['text']]
    assert body==wanted
    assert c['start_ms']<c['end_ms']<=t['duration_ms']+200
   for c,n in zip(t['cues'],t['cues'][1:]):assert c['end_ms']<=n['start_ms']
   checked+=1;cues_checked+=len(rows)
 usage=[json.loads(l) for l in (WORK/'usage.jsonl').read_text().splitlines()]
 summary=dict(created_at=datetime.now().astimezone().isoformat(),source_package=str(SOURCE),policy=POLICY,recordings=760,recordings_in_catalog=800,no_subtitle_instrumentals=40,cues=32260,contextual_audit_tracks=len(coverage),contextual_audit_batches=len(batches),review_model='gpt-6.1-sol',reasoning_efforts=sorted({r.get('effort') for r in usage if r.get('ok') and r.get('stage','').startswith(('audit_','review_'))}),changed_tracks=len({r['track_id'] for r in changes}),changed_cues=len({r['id'] for r in changes}),changed_fields=len(changes),changed_translation_fields=sum(r['field']=='translation' for r in changes),changed_original_fields=sum(r['field']=='text' for r in changes),chinese_mask_repairs=len(mask_overrides),remaining_chinese_missing_word_labels=sum('原词隐去' in c['translation'] for t in tracks for c in t['cues']),remaining_issues=len(issues),remaining_issue_tracks=len({r['track_id'] for r in issues}),source_word_changes_blocked=len(blocked),native_cantonese_preserved=True,three_user_display_tracks_preserved=True,timing_unchanged=True,cue_ids_unchanged=True,website_updated=False,original_package_unchanged=True,character_scan_after=collections.Counter(f['kind'] for f in flags),successful_model_requests=sum(bool(r.get('ok')) for r in usage),input_tokens=sum(r.get('input_tokens') or 0 for r in usage),output_tokens=sum(r.get('output_tokens') or 0 for r in usage))
 dump(DEST/'summary.json',summary)
 validation=dict(srt_files_checked=checked,subtitle_blocks_checked=cues_checked,all_760_tracks_contextually_reviewed=True,all_proposed_edits_independently_reviewed=True,exported_ids_and_timestamps_match_baseline=True,valid_numbering_and_time_bounds=True,no_new_overlaps=True,no_forbidden_character_residuals=True,no_raw_english_censor_masks_in_chinese=True,protected_tracks_unchanged=True)
 dump(DEST/'reports/验收.json',validation)
 (DEST/'README.md').write_text(f'''# 歌曲字幕全文核查修订版｜2026-12-05\n\n以2026-12-04最终版760份为底稿，对全部760个录音、32260条显示字幕进行了逐首上下文文本检查。保留40个无字幕纯音乐录音的原排除范围。\n\n- `srt/`：760份显示字幕，中文在前、原文在后；原生粤语按原词显示。\n- `original-srt/`：760份原语字幕。\n- `reports/逐条修改.tsv`：修改前后、原因及复审记录。\n- `reports/逐首检查.tsv`：全部760份的检查覆盖记录。\n- `reports/仍需原词或听辨依据.tsv`：本轮不能凭文本解决的原词或译义疑点。\n- `reports/字符检查.json`、`验收.json`：字符扫描及全量SRT验证。\n- `internal/`：最终cue内容、原cue映射与修订决策。\n\n本轮修订{summary['changed_tracks']}份字幕、{summary['changed_cues']}条cue，包含{summary['changed_translation_fields']}处中文字段修改和{summary['changed_original_fields']}处原文字段清理或中外文对换。语言改写经过独立请求复审；确定的字符残留通过规则清理与全量扫描验证。全部cue ID、数量及时间保持原样，《敢爱敢做》和三首用户指定的纯音乐展示保持原样。\n\n本轮核查范围为基本语言通顺、明显错义、乱码、多余符号、正文内释义及字段放反；没有重新听校或重做转录。仍有{summary['remaining_issues']}条文字问题需要更可靠的原词或听辨依据，列于独立清单；原语中的星号遮字保留；中文已清除英文遮字串，有明确参考时表达词义，无可靠依据时用“［原词隐去］”说明，不凭上下文补原词。此版本未更新网站或生产字幕库，旧交付未覆盖。\n''',encoding='utf-8')
 dump(WORK/'final-summary.json',summary)
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
