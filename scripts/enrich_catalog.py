"""Merge official display metadata, preserving observed IDs and the difference from inferred names."""
import argparse,json
from pathlib import Path

def joaat(s):
    h=0
    for b in s.lower().encode('utf-8'):
        h=((h+b)*1025)&0xffffffff;h^=h>>6
    h=h*9&0xffffffff
    return (h^(h>>11))*32769&0xffffffff

def merge(path,patchpath):
    rows=json.loads(path.read_text(encoding='utf-8')); patch=json.loads(patchpath.read_text(encoding='utf-8'))
    if not patch.keys()<={t['audio_id'] for t in rows}:raise ValueError('补丁含未知资源')
    for t in rows:
        update=patch.get(t['audio_id'],{})
        if 'trackid' in update or 'audio_id' in update:raise ValueError('补丁不能覆盖原始ID')
        t.update(update);names=set()
        for r in t['refs']:
            if t['layout']!='speech':continue
            if r['method']=='awc-radio-bank' and r.get('kind') and r.get('extra'):
                prefix='dj_'+r['kind']+('_'+r['program'] if r.get('program') else '')
                name=f"{prefix}_{int(r['extra'][0]):02}"
            elif r['method'].startswith('voice-table') and r.get('kind'):
                name=f"{r['kind']}_{r['take']:02}"
            else:continue
            if joaat(name)&0x1fffffff==int(t['stream_id'],16):names.add(name)
        if len(names)==1:t['resolved_wave_name']=next(iter(names));t['wave_name_source']='community context/take, checked against stored stream ID'
    tmp=path.with_suffix('.enriched');tmp.write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding='utf-8');tmp.replace(path)
    print(len(patch),'official metadata patches;',sum(bool(t.get('resolved_wave_name')) for t in rows),'verified context/take names')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('manifest',type=Path);p.add_argument('patch',type=Path);a=p.parse_args();merge(a.manifest,a.patch)
